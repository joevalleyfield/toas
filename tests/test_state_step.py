import json
from types import SimpleNamespace

import pytest

from toas.config import OperatorConfig
from toas.graph import (
    append_state_step_records,
    branch_policy_provenance,
    read_log,
    state_step_records,
)
from toas.llm import Settings
from toas.operator_api import step_state_once
from toas.runtime.model_invocation_contracts import resolve_model_invocation
from toas.runtime.state_step import (
    ToolOutcomeError,
    _compound_observation,
    _log_tool_failure,
    _merge_patch,
    _normalize_tool_call_aliases,
    _operator_observation,
    _parse_state_response,
    _reconcile_tool_outcomes,
    _sanitize_projected_tool_outcomes,
    _user_input_observations,
    _user_observation_inputs,
    _user_result_observations,
    build_state_step_packet,
    condense_inert_blocks,
    expand_inert_blocks,
    extract_inert_blocks_by_id,
    find_lineage_state_snapshot,
    find_state_turn_index_by_label,
    initial_state,
    is_state_turn_marker,
    list_state_templates,
    load_state_template,
    materialize_state_turns,
    observation_with_user_turns,
    parse_state_marker,
    parse_state_turn,
    partition_state_transcript,
    reconcile_state_lineage,
    render_state_template,
    render_state_turn,
    seed_state_turn,
    state_delta,
    state_records,
    step_state,
    transcript_observation_with_tool_outcomes,
    user_state_edit_needed,
)
from toas.runtime.step_generation_runtime import GenerationRunner


@pytest.mark.parametrize("format", ["yaml", "markdown"])
def test_state_turn_round_trips_normalized_state_and_observation(format):
    state = {"goal": "inspect", "notes": {"constraints": ["local"]}}
    observation = {"kind": "user_input", "content": "start"}
    rendered = render_state_turn(state, observation=observation, format=format)
    parsed = parse_state_turn(rendered)
    assert parsed["state"] == state
    assert parsed["observation"] == observation


def test_partition_selects_latest_state_turn_and_preserves_surrounding_conversation():
    transcript = (
        "## TOAS:USER\n\nEarlier.\n\n"
        + render_state_turn({"goal": "old"})
        + "\n## TOAS:STATE/1\n\nstate: {goal: current}\n\n"
        + "## TOAS:USER\n\nLater conversation.\n"
    )
    prefix_turns, state_turn, suffix_turns = partition_state_transcript(transcript)
    parsed = parse_state_turn(state_turn)
    assert parsed["state"] == {"goal": "current"}
    assert prefix_turns[0]["content"] == "Earlier."
    assert suffix_turns[0]["content"] == "Later conversation."


def test_partition_collects_trailing_user_and_control_turns():
    transcript = (
        "## TOAS:STATE/1\n\nstate: {goal: inspect}\n\n"
        "## TOAS:USER\n\nRead the manifest.\n\n"
        "## TOAS:CONTROL\n\n/queue approve q1\n"
    )

    _prefix, state_turn, suffix_turns = partition_state_transcript(transcript)
    parsed = parse_state_turn(state_turn)
    input_turns = [turn for turn in suffix_turns if turn.get("role") in {"user", "control"}]
    observation = observation_with_user_turns(parsed.get("observation"), input_turns)

    assert input_turns == [
        {"role": "user", "content": "Read the manifest."},
        {"role": "control", "content": "/queue approve q1"},
    ]
    assert observation["user_inputs"] == [{"content": "Read the manifest."}]
    assert "/queue approve q1" not in str(observation)


def test_control_results_are_observed_without_projecting_control_text():
    observation = observation_with_user_turns(
        {
            "kind": "toas.compound-observation/1",
            "operator_observation": "existing note",
            "control_results": [{"content": "prior result"}],
        },
        [
            {"role": "user", "content": "Inspect this."},
            {
                "role": "control",
                "content": "/pwd\n\n## RESULT\n\n/work/project",
            },
        ],
    )

    assert observation["user_inputs"] == [{"content": "Inspect this."}]
    assert observation["control_results"] == [
        {"content": "prior result"},
        {"content": "/work/project", "source": "control"},
    ]
    assert "/pwd" not in json.dumps(observation)


def test_state_diff_turn_round_trips(format="markdown"):
    patch = {"progress": ["read source"]}
    assert (
        parse_state_turn(render_state_turn({}, state_patch=patch, format=format))["state_patch"]
        == patch
    )


def test_seed_leaves_goal_open_for_operator_edit():
    state = initial_state()
    assert state["goal"] == ""
    assert parse_state_turn(seed_state_turn(format="markdown"))["state"] == state


def test_state_templates_catalog_listing_and_loading():
    templates = list_state_templates()
    assert "swe_v1" in templates
    assert "triage_v1" in templates

    swe = load_state_template("swe_v1")
    assert swe["name"] == "SWE State Template"
    assert swe["category"] == "state"
    assert swe["protocol"]["handle"] == "toas.state-step/1"
    assert swe["protocol"]["instructions_ref"] == "state/instructions_v1"
    assert "read_file" in swe["protocol"]["tools"]
    assert "notes" in swe["state_template"]

    triage = load_state_template("triage_v1")
    assert triage["name"] == "Triage State Template"
    assert triage["state_template"]["status"] == "investigating"
    assert "hypotheses" in triage["state_template"]
    assert triage["protocol"]["tools"] == ["read_file", "exec"]

    # Loading with state/ prefix
    assert load_state_template("state/swe_v1") == swe

    # Error handling
    with pytest.raises(RuntimeError, match="invalid state template"):
        load_state_template("")

    with pytest.raises(RuntimeError, match="missing state template: nonexistent"):
        load_state_template("nonexistent")


def test_template_driven_initial_state_and_rendering():
    # Default is swe_v1
    swe_state = initial_state()
    assert "notes" in swe_state
    assert swe_state["goal"] == ""

    # Explicit template
    triage_state = initial_state("triage_v1")
    assert triage_state["status"] == "investigating"
    assert "hypotheses" in triage_state

    # Render swe_v1 (fenced YAML by default)
    swe_turn = render_state_template("swe_v1")
    assert swe_turn.startswith("## TOAS:STATE/1\n\n```yaml\nprotocol:\n  handle: toas.state-step/1")
    assert swe_turn.rstrip().endswith("```")

    # Multiline strings inside state and pending_tools render as literal block scalars
    block_rendered = render_state_turn(
        {"goal": "demo", "notes": "line one\nline two", "trailing": "kept  \nnext"},
        pending_tools=[
            {"tool_name": "python_script", "args": {"script": "import os\nprint(os.getcwd())\n"}}
        ],
    )
    assert "notes: |-\n    line one\n    line two" in block_rendered
    assert "script: |\n      import os\n      print(os.getcwd())" in block_rendered
    roundtrip = parse_state_turn(block_rendered)
    assert roundtrip["state"]["notes"] == "line one\nline two"
    assert roundtrip["state"]["trailing"] == "kept  \nnext"
    assert roundtrip["pending_tools"][0]["args"]["script"] == "import os\nprint(os.getcwd())"
    assert "read_file" in swe_turn
    assert "Advance the supplied TOAS state" in swe_turn
    parsed_swe = parse_state_turn(swe_turn)
    assert parsed_swe["state"]["goal"] == ""
    assert parsed_swe["protocol"]["handle"] == "toas.state-step/1"

    # Render triage_v1
    triage_turn = render_state_template("triage_v1")
    assert triage_turn.startswith(
        "## TOAS:STATE/1\n\n```yaml\nprotocol:\n  handle: toas.state-step/triage_v1"
    )
    assert "tools:" in triage_turn
    assert "read_file" in triage_turn
    assert "Maintain the minimal triage state" in triage_turn
    parsed_triage = parse_state_turn(triage_turn)
    assert parsed_triage["state"]["status"] == "investigating"
    assert parsed_triage["protocol"]["handle"] == "toas.state-step/triage_v1"

    # Seed state turn with triage
    seeded_triage = seed_state_turn(template="triage_v1")
    assert parse_state_turn(seeded_triage)["state"]["status"] == "investigating"
    assert parse_state_turn(seeded_triage)["protocol"]["handle"] == "toas.state-step/triage_v1"

    # Seed state turn with explicit protocol override
    custom_seed = seed_state_turn(template="triage_v1", protocol="custom/1")
    assert parse_state_turn(custom_seed)["protocol"] == "custom/1"


def test_load_state_instructions():
    from toas.runtime.state_step import load_state_instructions

    swe_inst = load_state_instructions()
    assert "Advance the supplied TOAS state" in swe_inst
    assert "---" not in swe_inst

    triage_inst = load_state_instructions("state/triage_instructions_v1")
    assert "Maintain the minimal triage state" in triage_inst
    assert "---" not in triage_inst

    with pytest.raises(RuntimeError, match="missing state instructions asset: nonexistent"):
        load_state_instructions("nonexistent")

    from toas.assets.loader import PackagedAsset

    # Asset without frontmatter
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(
        "toas.assets.loader.load_packaged_asset",
        lambda *args, **kwargs: PackagedAsset(
            "prompts", "raw", ".txt", "Raw instructions without frontmatter"
        ),
    )
    assert load_state_instructions("raw") == "Raw instructions without frontmatter"
    monkeypatch.undo()


def test_expand_state_turn_protocol():
    from toas.runtime.state_step import expand_state_turn_protocol

    expanded_swe = expand_state_turn_protocol("swe_v1")
    assert expanded_swe["handle"] == "toas.state-step/1"
    assert "Advance the supplied TOAS state" in expanded_swe["instructions"]
    assert set(expanded_swe["tools"].keys()) == {
        "read_file",
        "replace_block",
        "exec",
        "write_file",
    }
    assert expanded_swe["tools"]["read_file"]["required_args"] == ["path"]
    assert "start_line" in expanded_swe["tools"]["read_file"]["optional_args"]
    assert expanded_swe["tools"]["read_file"]["arg_types"]["path"] == "str"
    assert expanded_swe["tools"]["exec"]["required_args"] == ["argv"]
    assert expanded_swe["tools"]["exec"]["arg_types"]["argv"] == "list[str]"
    assert expanded_swe["schema"]["state_patch"] == "object"
    assert expanded_swe["schema"]["tool_calls"] == [
        {
            "tool_name": "string",
            "args": "object",
            "label": "string (optional)",
            "target": "string (optional)",
        }
    ]
    assert expanded_swe["schema"]["report"] == "string"

    expanded_triage = expand_state_turn_protocol("triage_v1")
    assert expanded_triage["handle"] == "toas.state-step/triage_v1"
    assert "Maintain the minimal triage state" in expanded_triage["instructions"]
    assert set(expanded_triage["tools"].keys()) == {"read_file", "exec"}
    assert expanded_triage["tools"]["exec"]["required_args"] == ["argv"]
    assert expanded_triage["tools"]["exec"]["arg_types"]["argv"] == "list[str]"

    # Target as None defaults to base
    expanded_none = expand_state_turn_protocol()
    assert expanded_none["handle"] == "toas.state-step/1"
    assert "read_file" in expanded_none["tools"]
    assert "required_args" in expanded_none["tools"]["read_file"]
    assert "arg_types" in expanded_none["tools"]["read_file"]

    # Target as overlay with custom tools list
    custom = expand_state_turn_protocol({"tools": ["echo"]})
    assert "echo" in custom["tools"]
    assert custom["tools"]["echo"]["required_args"] == ["text"]
    assert custom["tools"]["echo"]["arg_types"]["text"] == "str"

    # Target with custom tool map including arg_types
    custom_map = expand_state_turn_protocol({"tools": {"custom_tool": {"arg_types": {"k": "str"}}}})
    assert "custom_tool" in custom_map["tools"]
    assert custom_map["tools"]["custom_tool"]["arg_types"] == {"k": "str"}

    # Target with custom schema
    custom_schema = expand_state_turn_protocol({"schema": {"extra": "string"}})
    assert custom_schema["schema"]["extra"] == "string"


def test_load_state_template_and_initial_state_validation(monkeypatch):
    from toas.assets.loader import PackagedAsset

    # Other RuntimeError from asset loader is re-raised
    monkeypatch.setattr(
        "toas.assets.loader.load_packaged_asset",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("corrupt asset store")),
    )
    with pytest.raises(RuntimeError, match="corrupt asset store"):
        load_state_template("swe_v1")

    # Invalid yaml syntax
    monkeypatch.setattr(
        "toas.assets.loader.load_packaged_asset",
        lambda *args, **kwargs: PackagedAsset("state", "bad", ".yaml", ": invalid: yaml:"),
    )
    with pytest.raises(RuntimeError, match="invalid state template yaml: bad"):
        load_state_template("bad")

    # Not a mapping
    monkeypatch.setattr(
        "toas.assets.loader.load_packaged_asset",
        lambda *args, **kwargs: PackagedAsset("state", "bad", ".yaml", "just a string"),
    )
    with pytest.raises(RuntimeError, match="invalid state template: bad"):
        load_state_template("bad")

    # Missing state_template
    monkeypatch.setattr(
        "toas.assets.loader.load_packaged_asset",
        lambda *args, **kwargs: PackagedAsset("state", "bad", ".yaml", "name: bad\n"),
    )
    with pytest.raises(
        RuntimeError, match="invalid state template: bad \\(missing state_template\\)"
    ):
        initial_state("bad")

    with pytest.raises(
        RuntimeError, match="invalid state template: bad \\(missing state_template\\)"
    ):
        render_state_template("bad")


def test_operator_api_route_and_explicit_model_packet_boundary(tmp_path):
    result = step_state_once(
        events_path=tmp_path / "events.jsonl",
        state={"goal": "inspect"},
        observation="start",
        generate=lambda _packet: {"content": '{"state_patch":{},"tool_calls":[]}'},
        execute_call=lambda _call: pytest.fail("inference must not execute tools"),
    )
    assert result["phase"] == "infer"
    path = tmp_path / "invocation-events.jsonl"
    path.write_text("", encoding="utf-8")
    request = [{"role": "user", "content": '{"state":{"goal":"x"}}'}]
    invocation = resolve_model_invocation(
        working=[],
        request_messages=request,
        operator_config=OperatorConfig(),
        base_settings=Settings(llm_base_url="http://model", llm_model="base"),
        settings_sources={
            "model": "default",
            "endpoint": "default",
            "api_key": "default",
            "transport": "default",
        },
        policy=type("Policy", (), {"extra_body": {}})(),
        events_path=path,
        project_messages=lambda _working: pytest.fail(
            "state packet must bypass conversation projection"
        ),
    )
    assert invocation.messages == request


def test_graph_state_writer_rejects_non_state_record_and_projection_skips_malformed_payload(
    tmp_path,
):
    path = tmp_path / "events.jsonl"
    with pytest.raises(ValueError, match="unsupported record kind"):
        append_state_step_records(
            str(path), [{"kind": "assistant", "role": "assistant", "content": "bad"}]
        )
    projected = branch_policy_provenance(
        [
            {"id": "m1", "role": "user", "content": "hi"},
            {"kind": "config_override", "related_to": "m1", "payload": []},
        ],
        head_id="m1",
    )
    assert projected["domains"] == {}
    with pytest.raises(ValueError, match="invalid tool outcome status"):
        ToolOutcomeError("retry", "must not retry")


def test_inference_accepts_patch_and_records_pending_calls_without_execution(tmp_path):
    events = tmp_path / "events.jsonl"
    observed = []
    packet_seen = []

    def generate(packet):
        packet_seen.append(packet)
        return {
            "content": json.dumps(
                {
                    "state_patch": {"notes": {"done": True}},
                    "tool_calls": [
                        {"tool_name": "echo", "args": {"text": "one"}},
                        {"tool_name": "echo", "args": {"text": "two"}},
                    ],
                }
            )
        }

    result = step_state(
        events_path=events,
        state={"goal": "inspect", "notes": {}},
        observation={"kind": "compound", "parts": ["latest"]},
        generate=generate,
        execute_call=lambda call: observed.append(call),
    )
    assert result["phase"] == "infer"
    assert result["state"] == {"goal": "inspect", "notes": {"done": True}}
    assert result["status"] == "pending"
    assert observed == []
    assert packet_seen[0]["observation"] == {
        "operator_observation": {"kind": "compound", "parts": ["latest"]},
        "tool_outcomes": [],
    }
    assert packet_seen[0]["tools"]["available"]
    assert [r["kind"] for r in read_log(str(events))] == [
        "state_transition",
        "state_diff",
        "state_snapshot",
        "state_observation",
        "state_tool_request",
    ]
    assert not any("role" in r for r in read_log(str(events)))


def test_next_step_executes_pending_batch_once_and_records_provenance(tmp_path):
    events = tmp_path / "events.jsonl"
    state = {"goal": "inspect"}
    response = {
        "content": json.dumps(
            {
                "state_patch": {"progress": ["started"]},
                "tool_calls": [
                    {"tool_name": "echo", "args": {"text": "one"}},
                    {"tool_name": "echo", "args": {"text": "two"}},
                ],
            }
        )
    }
    step_state(
        events_path=events,
        state=state,
        observation="first",
        generate=lambda _p: response,
        execute_call=lambda _c: None,
    )
    executed = []
    result = step_state(
        events_path=events,
        state={"goal": "operator edit"},
        observation="user edit",
        generate=lambda _p: pytest.fail("pending batch must run before inference"),
        execute_call=lambda call: executed.append(call["args"]["text"]) or {"ok": True},
    )
    assert result["status"] == "completed"
    assert executed == ["one", "two"]
    assert all(
        r["transition_id"] == result["transition_id"]
        for r in state_step_records(str(events))
        if r["kind"] == "state_tool_result"
    )
    packet_seen = []
    followup = step_state(
        events_path=events,
        state=state,
        observation="second",
        generate=lambda p: (
            packet_seen.append(p) or {"content": '{"state_patch":{},"tool_calls":[]}'}
        ),
        execute_call=lambda _c: None,
    )
    assert followup["phase"] == "infer"
    assert len(packet_seen[0]["observation"]["tool_outcomes"]) == 2
    assert executed == ["one", "two"]


def test_invalid_response_preserves_request_and_response_evidence(tmp_path):
    events = tmp_path / "events.jsonl"
    with pytest.raises(ValueError, match="invalid state-step JSON"):
        step_state(
            events_path=events,
            state={"goal": "keep"},
            observation={"source": "operator", "text": "inspect"},
            generate=lambda _p: {"content": "not json"},
            execute_call=lambda _c: None,
        )
    transition = next(
        record for record in read_log(str(events)) if record.get("kind") == "state_transition"
    )
    assert transition["kind"] == "state_transition"
    assert transition["status"] == "failed"
    assert transition["state_before"] == {"goal": "keep"}
    assert transition["request_packet"]["state"] == {"goal": "keep"}
    assert transition["request_packet"]["observation"]["operator_observation"] == {
        "source": "operator",
        "text": "inspect",
    }
    assert transition["response_content"] == "not json"
    assert "response preview='not json'" in transition["error"]


def test_running_batch_is_marked_indeterminate_and_never_retried(tmp_path):
    events = tmp_path / "events.jsonl"
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_crash",
                "status": "running",
                "tool_calls": [{"tool_name": "shell"}],
            }
        ],
    )
    calls = []
    result = step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _p: pytest.fail("must not infer while outcome is unknown"),
        execute_call=lambda call: calls.append(call),
    )
    assert result["status"] == "indeterminate"
    assert calls == []
    assert state_step_records(str(events))[-1]["status"] == "indeterminate"


def test_parser_rejects_invalid_turns_and_renderer_rejects_unknown_format():
    for text, message in [
        ("ordinary transcript", "must begin"),
        ("## TOAS:STATE/1\n\n{invalid: yaml: [", "invalid YAML"),
        ("## TOAS:STATE/1\n\n- item", "mapping"),
        ("## TOAS:STATE/1\n\nobservation: hi", "state mapping"),
        ("## TOAS:STATE-DIFF/1\n\nstate: {}", "state_patch mapping"),
    ]:
        with pytest.raises(ValueError, match=message):
            parse_state_turn(text)
    with pytest.raises(ValueError, match="format"):
        render_state_turn({}, format="toml")


@pytest.mark.parametrize(
    "content, message",
    [
        (None, "must contain JSON text"),
        ("[]", "must be a JSON object"),
        ('{"state_patch": [], "tool_calls": []}', "requires an object"),
        ('{"state_patch": {}, "tool_calls": [1]}', "requires an object"),
        ('{"state_patch": {}, "tool_calls": [], "outcome": "wait"}', "must be 'continue'"),
        (
            '{"state_patch": {}, "tool_calls": [{}], "outcome": "complete"}',
            "cannot request tool calls",
        ),
    ],
)
def test_invalid_response_variants_are_rejected_with_diagnostic_history(tmp_path, content, message):
    events = tmp_path / "events.jsonl"
    answer = (
        content
        if content is None
        else {"content": content, "_llm_call": {"requested_model": "test"}}
    )
    with pytest.raises(ValueError, match=message):
        step_state(
            events_path=events,
            state={},
            observation=None,
            generate=lambda _p: answer,
            execute_call=lambda _c: None,
        )
    transition = next(
        record for record in read_log(str(events)) if record.get("kind") == "state_transition"
    )
    assert transition["status"] == "failed"
    assert transition["failure_phase"] == "response_validation"
    assert "request_packet" in transition


def test_sparse_patch_deletes_keys_and_records_model_call_evidence(tmp_path):
    events = tmp_path / "events.jsonl"
    result = step_state(
        events_path=events,
        state={"keep": 1, "remove": 2},
        observation=None,
        generate=lambda _p: {
            "content": '{"state_patch":{"remove":null},"tool_calls":[]}',
            "_llm_call": {"requested_model": "model-a", "response_model": "model-b"},
        },
        execute_call=lambda _c: None,
    )
    transition = state_step_records(str(events))[0]
    assert result["state"] == {"keep": 1}
    assert transition["model_call"] == {"requested_model": "model-a", "response_model": "model-b"}
    assert state_records(events) == state_step_records(str(events))
    llm_calls = [r for r in read_log(str(events)) if r.get("kind") == "llm_call"]
    assert len(llm_calls) == 1
    assert llm_calls[0]["payload"]["requested_model"] == "model-a"
    assert llm_calls[0]["payload"]["transition_id"] == transition["transition_id"]


def test_terminal_outcome_prevents_implicit_followup_inference(tmp_path):
    events = tmp_path / "events.jsonl"
    result = step_state(
        events_path=events,
        state={"goal": "finish"},
        observation="done",
        generate=lambda _p: {"content": '{"state_patch":{},"tool_calls":[],"outcome":"complete"}'},
        execute_call=lambda _c: None,
    )
    assert result["outcome"] == "complete"
    next_result = step_state(
        events_path=events,
        state={"goal": "finish"},
        observation="still done",
        generate=lambda _p: pytest.fail("terminal outcome must stop inference"),
        execute_call=lambda _c: None,
    )
    assert next_result["phase"] == "terminal"
    edited = step_state(
        events_path=events,
        state={"goal": "new goal"},
        observation="restart from edited horizon",
        generate=lambda _p: {"content": '{"state_patch":{},"tool_calls":[]}'},
        execute_call=lambda _c: None,
    )
    assert edited["phase"] == "infer"


def test_failed_tool_call_is_recorded_and_later_calls_are_not_started(tmp_path):
    events = tmp_path / "events.jsonl"
    step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _p: {
            "content": (
                '{"state_patch":{},"tool_calls":['
                '{"tool_name":"read_file","args":{"path":"first.txt"}},'
                '{"tool_name":"read_file","args":{"path":"second.txt"}}]}'
            )
        },
        execute_call=lambda _c: None,
    )
    calls = []

    def fail(call):
        calls.append(call)
        raise RuntimeError("denied")

    result = step_state(
        events_path=events, state={}, observation=None, generate=lambda _p: None, execute_call=fail
    )
    assert result["status"] == "failed"
    assert len(calls) == 1
    assert state_step_records(str(events))[-2]["error"] == "denied"


def test_step_state_tool_failure_retains_tool_name_traceback_and_logs(tmp_path):
    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True, exist_ok=True)
    step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _p: {
            "content": '{"state_patch":{},"tool_calls":[{"tool_name":"get_structure","args":{"path":"."}}]}'
        },
        execute_call=lambda _c: None,
    )

    def fail_with_syntax_error(call):
        raise SyntaxError("invalid syntax in test.py", ("test.py", 3, 1, "bad syntax"))

    result = step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _p: None,
        execute_call=fail_with_syntax_error,
    )
    assert result["status"] == "failed"
    outcomes = result["outcomes"]
    assert len(outcomes) == 1
    assert outcomes[0]["tool_name"] == "get_structure"
    assert "test.py" in outcomes[0]["error"]
    assert "Traceback" in outcomes[0]["traceback"]

    records = state_step_records(str(events))
    tool_result_record = [r for r in records if r.get("kind") == "state_tool_result"][0]
    assert tool_result_record["tool_name"] == "get_structure"
    assert "test.py" in tool_result_record["error"]
    assert "Traceback" in tool_result_record["traceback"]

    error_log_file = tmp_path / ".toas" / "error.log"
    assert error_log_file.exists()
    logged_lines = error_log_file.read_text(encoding="utf-8").strip().splitlines()
    assert any("tool_execution_failed" in line and "get_structure" in line for line in logged_lines)


def test_state_step_small_helpers_cover_sparse_and_observation_edges(tmp_path):
    from toas.runtime import state_step as module

    assert _parse_state_response('```json\n{"ok": true}\n```') == {"ok": True}
    with pytest.raises(ValueError, match="missing callable name"):
        _normalize_tool_call_aliases([{"args": {}}])
    assert state_delta(
        {"gone": 1, "same": {"x": 1, "y": 2}, "changed": [1]},
        {"same": {"x": 3}, "changed": [2], "new": True},
    ) == {"changed": [2], "gone": None, "new": True, "same": {"x": 3, "y": None}}
    assert _merge_patch({"nested": {"keep": 1}}, {"nested": {"drop": None}}) == {
        "nested": {"keep": 1}
    }
    assert (
        _operator_observation(
            {"kind": "toas.compound-observation/1", "operator_observation": "note"}
        )
        == "note"
    )
    compound = {"kind": "toas.compound-observation/1", "user_inputs": [{"content": "x"}, 7]}
    assert _user_observation_inputs(compound) == [{"content": "x"}]
    assert _user_observation_inputs("plain") == []
    assert transcript_observation_with_tool_outcomes(
        {
            "kind": "toas.compound-observation/1",
            "operator_observation": "note",
            "user_inputs": [{"content": "prompt"}],
            "control_results": [{"content": "result"}],
        },
        [{"status": "completed"}],
    ) == {
        "kind": "toas.compound-observation/1",
        "operator_observation": "note",
        "tool_outcomes": [{"status": "completed"}],
        "user_inputs": [{"content": "prompt"}],
        "control_results": [{"content": "result"}],
    }
    assert transcript_observation_with_tool_outcomes("plain", []) == {
        "kind": "toas.compound-observation/1",
        "operator_observation": "plain",
        "tool_outcomes": [],
    }
    fenced = "```text block_id=ib_x\nbody\n```"
    ref = "```text block_id=ib_x\n(ref: ib_x)\n```"
    assert condense_inert_blocks(ref) == ref
    assert expand_inert_blocks("```text block_id=ib_missing\n(ref: ib_missing)\n```", {}).endswith(
        "```"
    )
    assert expand_inert_blocks(
        "```text lines=1-2 block_id=ib_x\n(ref: ib_x)\n```", {"ib_x": "body"}
    ).endswith("(ref: ib_x)\n```")
    records = [{"payload": {"stdout": fenced}, "content": "```text block_id=ib_y\nother\n```"}]
    assert module.extract_inert_blocks_by_id(records) == {"ib_x": "body", "ib_y": "other"}
    assert module.extract_inert_blocks_by_id(fenced) == {"ib_x": "body"}
    _log_tool_failure(
        path=tmp_path / "events.jsonl",
        transition_id="t",
        index=0,
        tool_name="shell",
        call={},
        status="failed",
        error="x",
        traceback=None,
    )


def test_user_state_edit_detection_compares_snapshot_and_observation(tmp_path):
    events = tmp_path / "events.jsonl"
    assert user_state_edit_needed(
        events_path=events, state={"goal": "new"}, observation=None, has_user_tool_calls=False
    )
    append_state_step_records(
        str(events),
        [
            {"kind": "state_snapshot", "state": {"goal": "same"}},
            {
                "kind": "state_observation",
                "observation": {
                    "kind": "toas.compound-observation/1",
                    "operator_observation": "old",
                },
            },
        ],
    )
    assert not user_state_edit_needed(
        events_path=events, state={"goal": "same"}, observation="old", has_user_tool_calls=False
    )
    assert user_state_edit_needed(
        events_path=events, state={"goal": "same"}, observation="old", has_user_tool_calls=True
    )
    assert user_state_edit_needed(
        events_path=events, state={"goal": "same"}, observation="new", has_user_tool_calls=False
    )


def test_state_step_user_batch_consolidation_and_idempotency(tmp_path):
    events = tmp_path / "events.jsonl"
    calls = []
    result = step_state(
        events_path=events,
        state={"goal": "new"},
        observation="look",
        user_tool_calls=[{"tool_name": "echo", "args": {"text": "hi"}}],
        user_turn_digest="user-turn-1",
        generate=lambda _: pytest.fail("user intent does not infer"),
        execute_call=lambda _: None,
        execute_user_call=lambda call: calls.append(call) or [{"role": "result", "content": "hi"}],
    )
    assert result["phase"] == "consolidate_user" and result["status"] == "completed"
    assert calls[0]["tool_name"] == "echo"
    repeated = step_state(
        events_path=events,
        state={"goal": "new"},
        observation="edited",
        user_turn_digest="user-turn-1",
        generate=lambda _: pytest.fail("digest replay must not execute"),
        execute_call=lambda _: pytest.fail("digest replay must not execute"),
    )
    assert repeated["transition_id"] == result["transition_id"]
    assert repeated["observation"]["operator_observation"] == "look"


def test_user_batch_observation_projects_user_inputs(tmp_path):
    events = tmp_path / "events.jsonl"
    result = step_state(
        events_path=events,
        state={},
        observation={
            "kind": "toas.compound-observation/1",
            "operator_observation": "note",
            "user_inputs": [{"content": "follow this"}],
        },
        user_turn_digest="with-input",
        generate=lambda _: None,
        execute_call=lambda _: None,
    )
    assert result["observation"]["user_inputs"] == [{"content": "follow this"}]


@pytest.mark.parametrize("failure_kind", ["payload", "typed", "exception", "unavailable"])
def test_state_step_user_batch_records_failure_and_stops(failure_kind, tmp_path):
    events = tmp_path / "events.jsonl"

    def execute(_call):
        if failure_kind == "payload":
            return [
                {
                    "payload": {
                        "ok": False,
                        "outcome": "unexpected",
                        "summary": "stopped",
                        "tool_name": "shell",
                        "traceback": "trace",
                    }
                }
            ]
        if failure_kind == "typed":
            raise ToolOutcomeError("indeterminate", "unknown", tool_name="python", traceback="tb")
        raise RuntimeError("denied")

    result = step_state(
        events_path=events,
        state={},
        observation=None,
        user_tool_calls=[{"tool_name": "echo", "args": {}}, {"tool_name": "echo", "args": {}}],
        user_turn_digest="digest",
        generate=lambda _: None,
        execute_call=lambda _: None,
        execute_user_call=None if failure_kind == "unavailable" else execute,
    )
    assert result["status"] in {"cancelled", "indeterminate", "failed"}
    assert len(result["outcomes"]) == 1
    assert [r for r in state_step_records(str(events)) if r["kind"] == "state_tool_result"]


def test_state_step_preview_and_pending_batch_error_paths(tmp_path):
    from toas.runtime.state_step import preview_state_request

    events = tmp_path / "events.jsonl"
    assert preview_state_request(events_path=events, state={}, observation=None)["phase"] == "infer"
    step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _: {
            "content": '```json\n{"state_patch":{},"tool_calls":[{"tool_name":"echo","args":{}}]}\n```'
        },
        execute_call=lambda _: None,
        message_id="message-id",
    )
    preview = preview_state_request(events_path=events, state={}, observation=None)
    assert preview["phase"] == "execute_batch"
    err = step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _: None,
        execute_call=lambda _: (_ for _ in ()).throw(
            ToolOutcomeError("cancelled", "stopped", tool_name="echo", traceback="tb")
        ),
    )
    assert err["status"] == "cancelled"
    assert preview_state_request(events_path=events, state={}, observation=None)["phase"] == "infer"


def test_state_step_user_running_recovery_and_pending_running_recovery(tmp_path):
    events = tmp_path / "events.jsonl"
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "u",
                "source": "user",
                "user_turn_digest": "d",
                "status": "running",
                "state_after": {},
                "observation": {},
                "tool_calls": [{"tool_name": "echo"}],
            }
        ],
    )
    recovered = step_state(
        events_path=events,
        state={},
        observation="new",
        user_turn_digest="d",
        generate=lambda _: None,
        execute_call=lambda _: None,
    )
    assert recovered["status"] == "indeterminate"
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "m",
                "source": "model",
                "status": "running",
                "tool_calls": [{"tool_name": "echo"}],
            }
        ],
    )
    no_retry = step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _: None,
        execute_call=lambda _: pytest.fail("running batch must not retry"),
    )
    assert no_retry["status"] == "indeterminate"


def test_user_recovery_uses_prior_failures_and_builds_missing_observation(tmp_path):
    events = tmp_path / "events.jsonl"
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "u1",
                "source": "user",
                "user_turn_digest": "failed",
                "status": "running",
                "state_after": {},
                "tool_calls": [{"tool_name": "echo"}],
            },
            {
                "kind": "state_tool_result",
                "transition_id": "u1",
                "status": "cancelled",
                "error": "stop",
            },
            {
                "kind": "state_transition",
                "transition_id": "u2",
                "source": "user",
                "user_turn_digest": "done",
                "status": "completed",
                "state_after": {},
                "observation": "carried note",
                "tool_calls": [],
            },
            {
                "kind": "state_transition",
                "transition_id": "u3",
                "source": "user",
                "user_turn_digest": "all-done",
                "status": "running",
                "state_after": {},
                "tool_calls": [{"tool_name": "echo"}],
            },
            {"kind": "state_tool_result", "transition_id": "u3", "status": "completed"},
        ],
    )
    failed = step_state(
        events_path=events,
        state={},
        observation=None,
        user_turn_digest="failed",
        generate=lambda _: None,
        execute_call=lambda _: None,
    )
    assert failed["status"] == "cancelled"
    done = step_state(
        events_path=events,
        state={},
        observation="fallback",
        user_turn_digest="done",
        generate=lambda _: None,
        execute_call=lambda _: None,
    )
    assert done["observation"]["operator_observation"] == "fallback"
    completed = step_state(
        events_path=events,
        state={},
        observation=None,
        user_turn_digest="all-done",
        generate=lambda _: None,
        execute_call=lambda _: None,
    )
    assert completed["status"] == "completed"


def test_state_parser_error_shapes_and_renderer_user_calls():
    for content, message in (
        ("instructions: 1\nstate: {}", "instructions must be a string"),
        ("user_tool_calls: [1]\nstate: {}", "user_tool_calls must be an array"),
        ("pending_tools: [1]\nstate: {}", "pending_tools must be an array"),
        ("tool_calls: [1]\nstate: {}", "tool_calls must be an array"),
    ):
        with pytest.raises(ValueError, match=message):
            parse_state_turn("## TOAS:STATE/1\n\n" + content)
    parsed = parse_state_turn(
        render_state_turn(
            {}, user_tool_calls=[{"tool_name": "echo"}], pending_tools=[{"tool_name": "read_file"}]
        )
    )
    assert parsed["user_tool_calls"] == [{"tool_name": "echo"}]
    assert parsed["pending_tools"] == parsed["tool_calls"] == [{"tool_name": "read_file"}]


def test_state_outcome_reconciliation_handles_dict_scalar_and_unmatched_results():
    prior = [
        {"index": 9, "result": {"role": "result", "content": "old", "payload": {"secret": 1}}},
        {"index": 10, "result": "scalar"},
    ]
    result = _reconcile_tool_outcomes(prior, ["one", "two", "extra"])
    assert result[0]["index"] == 0
    assert result[0]["result"] == [{"role": "result", "content": "one"}]
    assert result[1]["result"] == [{"role": "result", "content": "two", "projection_lane": "user"}]
    assert result[2]["source"] == "user" and result[2]["result"][0]["content"] == "extra"
    assert _reconcile_tool_outcomes([{"result": [None, {}, {}]}], ["only"])[0]["result"] == [
        {"role": "result", "content": "only", "projection_lane": "user"}
    ]
    assert _sanitize_projected_tool_outcomes(
        [{"result": ["kept", {"content": "x", "payload": {"internal": 1}}]}]
    ) == [{"result": ["kept", {"content": "x"}]}]


def test_compound_observation_reconciles_transcript_and_prior_records(tmp_path):
    events = tmp_path / "events.jsonl"
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "t",
                "status": "failed",
                "tool_calls": [{"tool_name": "echo"}],
            },
            {
                "kind": "state_tool_result",
                "transition_id": "t",
                "status": "failed",
                "result": [{"role": "result", "content": "old"}],
            },
        ],
    )
    observation = _compound_observation(
        state_records(str(events)),
        {
            "kind": "toas.compound-observation/1",
            "operator_observation": "operator",
            "user_inputs": [{"content": "prompt"}],
        },
        session_text=(
            "## TOAS:STATE/1\n\nstate: {}\n\n## TOAS:USER\n\nnew prompt\n\n## RESULT\n\nnew result"
        ),
    )
    assert observation["operator_observation"] == "operator"
    assert observation["user_inputs"] == [{"content": "prompt"}]
    assert observation["tool_outcomes"][0]["result"][0]["content"] == "new result"
    assert (
        _compound_observation(
            [], {"kind": "toas.compound-observation/1", "operator_observation": "x"}
        )["operator_observation"]
        == "x"
    )


def test_compound_observation_prefers_prior_user_outcome_and_covers_fallback_sources():
    from toas.runtime.state_step import _compound_observation

    user_history = [
        {"kind": "state_transition", "transition_id": "u", "source": "user", "status": "completed"},
        {"kind": "state_observation", "transition_id": "u", "observation": {"source": "prior"}},
    ]
    assert _compound_observation(user_history, "ignored")["source"] == "prior"
    prior_outcome = [
        {"kind": "state_transition", "transition_id": "m", "status": "failed"},
        {"kind": "state_tool_result", "transition_id": "m", "status": "failed"},
    ]
    assert (
        _compound_observation(prior_outcome, {"user_results": ["result"]})["tool_outcomes"][0][
            "status"
        ]
        == "failed"
    )
    assert (
        _compound_observation([], {"tool_outcomes": [{"status": "kept"}]})["tool_outcomes"][0][
            "status"
        ]
        == "kept"
    )
    assert _compound_observation([], {"control_results": [{"content": "control"}]})[
        "control_results"
    ] == [{"content": "control"}]
    assert (
        _compound_observation([], "plain", session_text="not a state transcript")["tool_outcomes"]
        == []
    )
    assert _compound_observation(
        [], {"tool_outcomes": [{"status": "kept"}]}, session_text="## TOAS:STATE/1\n\nstate: {}"
    )["tool_outcomes"] == [{"status": "kept"}]


def test_preview_terminal_and_invalid_tool_call_evidence(tmp_path):
    from toas.runtime.state_step import preview_state_request

    events = tmp_path / "events.jsonl"
    step_state(
        events_path=events,
        state={"goal": "done"},
        observation=None,
        generate=lambda _: {"content": '{"state_patch":{},"tool_calls":[],"outcome":"complete"}'},
        execute_call=lambda _: None,
    )
    assert (
        preview_state_request(events_path=events, state={"goal": "done"}, observation=None)["phase"]
        == "terminal"
    )
    with pytest.raises(ValueError, match="missing callable name"):
        step_state(
            events_path=events,
            state={"goal": "next"},
            observation=None,
            generate=lambda _: {"content": '{"state_patch":{},"tool_calls":[{"args":{}}]}'},
            execute_call=lambda _: None,
        )
    invalid = read_log(str(events))[-1]
    assert invalid["failure_phase"] == "response_validation"


def test_log_tool_failure_swallows_logging_errors_and_state_lineage_empty_paths(
    monkeypatch, tmp_path
):
    from toas.runtime import async_activity_store_impl

    monkeypatch.setattr(
        async_activity_store_impl,
        "error_log",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("disk")),
    )
    _log_tool_failure(
        path=tmp_path / "events.jsonl",
        transition_id="t",
        index=0,
        tool_name="echo",
        call={},
        status="failed",
        error="x",
        traceback="tb",
    )
    assert (
        materialize_state_turns(
            events_path=tmp_path / "events.jsonl", unmaterialized_turns=[], parent_id=None
        )
        == []
    )


def test_generation_runner_resolves_and_executes_explicit_state_packet(monkeypatch, tmp_path):
    from toas.runtime import step_generation_runtime

    runner = GenerationRunner.__new__(GenerationRunner)
    runner.deps = SimpleNamespace(
        project_llm_input_from_messages=lambda _messages: pytest.fail(
            "conversation projection must be skipped"
        ),
        resolve_selected_endpoint=lambda _working: None,
        resolve_selected_model=lambda _working: None,
        resolve_secret=lambda **_kwargs: "secret",
    )
    runner.operator_config = object()
    runner.base_settings = object()
    runner.settings_sources = {"test": "test"}
    runner.policy = object()
    runner.events_path = tmp_path / "events.jsonl"
    runner.llm_stream_mode = None
    captured = {}
    monkeypatch.setattr(
        step_generation_runtime,
        "resolve_model_invocation",
        lambda **kwargs: captured.update(kwargs) or "plan",
    )
    assert runner.prepare_state_request({"state": {"goal": "x"}}) == "plan"
    assert captured["working"] == []
    assert json.loads(captured["request_messages"][0]["content"]) == {"state": {"goal": "x"}}
    assert (
        runner.prepare_state_request(
            {"request_messages": [{"role": "system", "content": "prompt"}]}
        )
        == "plan"
    )
    assert captured["request_messages"] == [{"role": "system", "content": "prompt"}]

    monkeypatch.setattr(GenerationRunner, "prepare_state_request", lambda _self, _packet: "plan")
    monkeypatch.setattr(GenerationRunner, "execute_with_retry", lambda _self, _plan: "result")
    monkeypatch.setattr(
        GenerationRunner,
        "build_artifacts",
        lambda _self, _plan, _result: {"content": "answer"},
    )
    assert runner.generate_state_packet({"state": {}}) == {"content": "answer"}


def test_state_turn_parses_and_renders_state_ordinal():
    assert is_state_turn_marker("## TOAS:STATE/1")
    assert is_state_turn_marker("## TOAS:STATE/42")
    assert is_state_turn_marker("## TOAS:STATE-DIFF/3")
    assert not is_state_turn_marker("## TOAS:USER")

    rendered = render_state_turn({"goal": "step 3"}, state_number=3)
    assert rendered.startswith("## TOAS:STATE/3\n")
    parsed = parse_state_turn(rendered)
    assert parsed["state_number"] == 3
    assert parsed["state"] == {"goal": "step 3"}

    diff_rendered = render_state_turn({}, state_patch={"goal": "patched"}, state_number=4)
    assert diff_rendered.startswith("## TOAS:STATE-DIFF/4\n")
    parsed_diff = parse_state_turn(diff_rendered)
    assert parsed_diff["state_number"] == 4
    assert parsed_diff["state_patch"] == {"goal": "patched"}


def test_state_turn_parses_and_renders_handles_and_vectors():
    # 1. is_state_turn_marker accepts named handles and vectors
    assert is_state_turn_marker("## TOAS:STATE [[alpha]]")
    assert is_state_turn_marker("## TOAS:STATE [[alpha]] [key:true]")
    assert is_state_turn_marker("## TOAS:STATE [[alpha]] [key]")
    assert is_state_turn_marker("## TOAS:STATE/alpha")
    assert is_state_turn_marker("## TOAS:STATE-DIFF [[alpha->bravo]]")
    assert is_state_turn_marker("## TOAS:STATE-DIFF [[alpha->delta]] [key:true]")
    assert is_state_turn_marker("## TOAS:STATE-DIFF/alpha->bravo")
    assert not is_state_turn_marker("## TOAS:USER [[alpha]]")
    assert not is_state_turn_marker("## TOAS:STATE invalid")

    # 2. render_state_turn with handle and key trailer
    rendered_node = render_state_turn({"goal": "node"}, handle="alpha", is_key=True)
    assert rendered_node.startswith("## TOAS:STATE [[alpha]] [key:true]\n")
    parsed_node = parse_state_turn(rendered_node)
    assert parsed_node["handle"] == "alpha"
    assert parsed_node["is_key"] is True
    assert parsed_node["state"] == {"goal": "node"}

    # 3. render_state_turn with vector
    rendered_vector = render_state_turn(
        {}, state_patch={"goal": "patched"}, vector=("alpha", "bravo")
    )
    assert rendered_vector.startswith("## TOAS:STATE-DIFF [[alpha->bravo]]\n")
    parsed_vector = parse_state_turn(rendered_vector)
    assert parsed_vector["handle"] == "alpha->bravo"
    assert parsed_vector["source_handle"] == "alpha"
    assert parsed_vector["target_handle"] == "bravo"
    assert parsed_vector["is_key"] is False
    assert parsed_vector["state_patch"] == {"goal": "patched"}

    # 4. find_state_turn_index_by_label with handles and vectors
    turns = [
        {
            "role": "state",
            "content": "state: {step: 1}",
            "marker": "## TOAS:STATE [[alpha]] [key:true]",
        },
        {
            "role": "state-diff",
            "content": "state_patch: {step: 2}",
            "marker": "## TOAS:STATE-DIFF [[alpha->bravo]]",
        },
        {"role": "state", "content": "state: {step: 2}", "marker": "## TOAS:STATE [[bravo]]"},
        {"role": "state", "content": "state: {step: 3}", "marker": "## TOAS:STATE/3 [[charlie]]"},
    ]
    assert find_state_turn_index_by_label(turns, "alpha") == 0
    assert find_state_turn_index_by_label(turns, "[[alpha]]") == 0
    assert find_state_turn_index_by_label(turns, "## TOAS:STATE [[alpha]]") == 0
    assert find_state_turn_index_by_label(turns, "alpha->bravo") == 1
    assert find_state_turn_index_by_label(turns, "[[alpha->bravo]]") == 1
    assert find_state_turn_index_by_label(turns, "TOAS:STATE-DIFF [[alpha->bravo]]") == 1
    assert find_state_turn_index_by_label(turns, "bravo") == 2
    assert find_state_turn_index_by_label(turns, "3") == 3

    # 5. edge coverage: parse_state_marker on invalid line, digit-only bracket, and unparseable marker fallback
    assert parse_state_marker("invalid") is None
    parsed_digit_handle = parse_state_marker("## TOAS:STATE [[2]]")
    assert parsed_digit_handle is not None and parsed_digit_handle["state_number"] == 2
    fallback_turn = parse_state_turn({"role": "state", "content": "state: {}", "marker": "invalid"})
    assert fallback_turn["handle"] == "1"
    assert fallback_turn["state_number"] == 1


def test_state_turn_renders_and_parses_pending_tools():
    tools = [{"tool_name": "get_structure", "args": {"path": "tasks/open"}}]
    rendered = render_state_turn({"goal": "explore"}, pending_tools=tools, state_number=2)
    assert "pending_tools:" in rendered
    assert "get_structure" in rendered
    parsed = parse_state_turn(rendered)
    assert parsed["pending_tools"] == tools
    assert parsed["tool_calls"] == tools

    # Empty tools are omitted
    rendered_empty = render_state_turn({"goal": "explore"}, pending_tools=[], state_number=2)
    assert "pending_tools:" not in rendered_empty


def test_condense_and_expand_inert_blocks_with_block_id():
    full_output = (
        "## RESULT\n\n"
        "[OK] shell: exit=0\n"
        "stdout:\n"
        '````markdown toas-output kind=file source="cat file.txt" potency=inert path=file.txt block_id=ib_1234567890abcdef\n'
        "first line\n"
        "second line\n"
        "````"
    )
    condensed = condense_inert_blocks(full_output)
    assert "(ref: ib_1234567890abcdef)" in condensed
    assert "first line" not in condensed

    # Expanding restores original content
    blocks_by_id = {"ib_1234567890abcdef": "first line\nsecond line"}
    expanded = expand_inert_blocks(condensed, blocks_by_id)
    assert expanded == full_output


def test_build_state_step_packet_expands_condensed_inert_references(tmp_path):
    events = tmp_path / "events.jsonl"
    events.touch()
    session_text = (
        "## TOAS:USER\n\n"
        "## RESULT\n\n"
        "[OK] shell: exit=0\n"
        '````markdown toas-output kind=file source="cat doc.txt" potency=inert path=doc.txt block_id=ib_testblock123456\n'
        "Line A\n"
        "Line B\n"
        "````\n\n"
        "## TOAS:STATE/1\n\nstate: {goal: read}\n"
    )
    obs = {
        "kind": "toas.compound-observation/1",
        "user_inputs": [
            {
                "content": (
                    "## RESULT\n\n"
                    "[OK] shell: exit=0\n"
                    '````markdown toas-output kind=file source="cat doc.txt" potency=inert path=doc.txt block_id=ib_testblock123456\n'
                    "(ref: ib_testblock123456)\n"
                    "````"
                )
            }
        ],
    }
    packet = build_state_step_packet(
        events_path=events,
        state={"goal": "read"},
        observation=obs,
        session_text=session_text,
    )
    projected_content = packet["observation"]["user_inputs"][0]["content"]
    assert "Line A" in projected_content
    assert "Line B" in projected_content
    assert "(ref: ib_testblock123456)" not in projected_content


def test_build_state_step_packet_expands_references_from_durable_events(tmp_path):
    events = tmp_path / "events.jsonl"
    full_output = (
        "## RESULT\n\n"
        "[OK] shell: exit=0\n"
        '````markdown toas-output kind=file source="cat doc.txt" potency=inert path=doc.txt block_id=ib_durable123\n'
        "Line 1 from durable events\n"
        "Line 2 from durable events\n"
        "````"
    )
    # Write durable record containing the full block in a state_observation
    record = {
        "kind": "state_observation",
        "transition_id": "st_prev",
        "observation": {
            "kind": "toas.compound-observation/1",
            "tool_outcomes": [{"stdout": full_output}],
        },
    }
    events.write_text(json.dumps(record) + "\n", encoding="utf-8")

    # Working session.md only has the condensed reference
    session_text = (
        "## TOAS:STATE/1\n\nstate: {goal: read}\n\n"
        "## TOAS:USER\n\n"
        "## RESULT\n\n"
        "[OK] shell: exit=0\n"
        '````markdown toas-output kind=file source="cat doc.txt" potency=inert path=doc.txt block_id=ib_durable123\n'
        "(ref: ib_durable123)\n"
        "````\n"
    )
    obs = {
        "kind": "toas.compound-observation/1",
        "user_inputs": [
            {
                "content": (
                    "## RESULT\n\n"
                    "[OK] shell: exit=0\n"
                    '````markdown toas-output kind=file source="cat doc.txt" potency=inert path=doc.txt block_id=ib_durable123\n'
                    "(ref: ib_durable123)\n"
                    "````"
                )
            }
        ],
    }
    state = {
        "goal": "read",
        "artifact": ("````markdown block_id=ib_durable123\n(ref: ib_durable123)\n````"),
    }
    packet = build_state_step_packet(
        events_path=events,
        state=state,
        observation=obs,
        session_text=session_text,
    )
    projected = packet["observation"]["user_inputs"][0]["content"]
    assert "Line 1 from durable events" in projected
    assert "Line 2 from durable events" in projected
    assert packet["state"]["artifact"].startswith("````markdown block_id=ib_durable123")
    assert "Line 1 from durable events" in packet["state"]["artifact"]


def test_build_multi_state_sequence_packet_expands_references(tmp_path):
    from toas.runtime.state_step import build_multi_state_sequence_packet

    events = tmp_path / "events.jsonl"
    record = {
        "kind": "tool_result",
        "payload": {
            "stdout": ("```python block_id=ib_seq999\ndef sequence_code():\n    return True\n```")
        },
    }
    events.write_text(json.dumps(record) + "\n", encoding="utf-8")

    turns = [
        {"role": "state", "content": "state: {step: 1}", "marker": "## TOAS:STATE [[alpha]]"},
        {
            "role": "user",
            "content": ("Here is the code:\n```python block_id=ib_seq999\n(ref: ib_seq999)\n```"),
        },
    ]
    state = {
        "step": 1,
        "code_block": "```python block_id=ib_seq999\n(ref: ib_seq999)\n```",
    }
    packet = build_multi_state_sequence_packet(
        events_path=events,
        state=state,
        turns=turns,
        start_index=0,
    )
    # Check messages and state expanded
    user_msg = packet["request_messages"][2]["content"]
    assert "def sequence_code():" in user_msg
    assert "def sequence_code():" in packet["state"]["code_block"]
    assert "definitions" in packet["tools"]
    assert packet["tools"]["definitions"]["read_file"]["required_args"] == ["path"]
    sys_msg = packet["request_messages"][0]["content"]
    assert "Available tools, argument definitions, and type signatures:" in sys_msg
    assert '"read_file"' in sys_msg


@pytest.mark.parametrize("sequence", [False, True])
def test_state_packet_whole_and_range_references_use_authored_block(tmp_path, sequence):
    from toas.runtime.state_step import build_multi_state_sequence_packet
    from toas.transcript import parse_transcript

    events = tmp_path / "events.jsonl"
    events.write_text(
        json.dumps(
            {
                "kind": "tool_result",
                "payload": {"stdout": "```text block_id=ib_edit\nOld first\nOld second\n```"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    session = (
        "## TOAS:USER\n\n```python block_id=ib_edit\nNew first\nNew second\n```\n\n"
        "## TOAS:STATE/1\n\nstate: {goal: read}\n"
    )
    state = {"whole": {"ref": "ib_edit"}, "slice": {"ref": "ib_edit:2-2"}}
    if sequence:
        packet = build_multi_state_sequence_packet(
            events_path=events,
            state=state,
            turns=parse_transcript(session),
            start_index=1,
            session_text=session,
        )
    else:
        packet = build_state_step_packet(
            events_path=events,
            state=state,
            observation={},
            session_text=session,
        )
    assert packet["state"]["whole"].startswith("```python block_id=ib_edit")
    assert "New first\nNew second" in packet["state"]["whole"]
    assert "Old" not in packet["state"]["whole"]
    assert packet["state"]["slice"].startswith("```python ")
    assert "New second" in packet["state"]["slice"]
    assert "New first" not in packet["state"]["slice"]


def test_extract_inert_blocks_by_id_handles_nested_structures():
    data = {
        "outer": [
            (
                "tuple_elem",
                {
                    "nested_stdout": (
                        "```text block_id=ib_nested1\n"
                        "nested body\n"
                        "```\n"
                        "```text block_id=ib_refonly\n"
                        "(ref: ib_refonly)\n"
                        "```"
                    )
                },
            )
        ]
    }
    blocks = extract_inert_blocks_by_id(data)
    assert blocks == {"ib_nested1": "nested body"}


def test_expand_inert_blocks_unresolved_references_fail_soft():
    content = "```text block_id=ib_missing\n(ref: ib_missing)\n```"
    expanded = expand_inert_blocks(content, {})
    assert expanded == content


def test_expand_inert_blocks_standalone_reference_and_full_blocks():
    full_block = (
        "````markdown toas-output kind=file path=spec.md block_id=ib_spec42\n"
        "# Specification\n"
        "1. Do this\n"
        "````"
    )
    # Standalone reference expands to the full block
    standalone_ref = "(ref: ib_spec42)"
    expanded = expand_inert_blocks(
        standalone_ref,
        blocks_by_id={"ib_spec42": "# Specification\n1. Do this"},
        full_blocks_by_id={"ib_spec42": full_block},
    )
    assert expanded == full_block

    # Fallback to body when full block is not provided
    expanded_body = expand_inert_blocks(
        standalone_ref,
        blocks_by_id={"ib_spec42": "# Specification\n1. Do this"},
    )
    assert expanded_body == "# Specification\n1. Do this"

    # Preserves reference if unknown
    assert (
        expand_inert_blocks("(ref: ib_unknown)", blocks_by_id={"ib_spec42": "body"})
        == "(ref: ib_unknown)"
    )

    # Cycle protection in standalone expansion
    cycle_ref = "(ref: ib_self)"
    assert (
        expand_inert_blocks(cycle_ref, blocks_by_id={"ib_self": "(ref: ib_self)"})
        == "(ref: ib_self)"
    )


def test_expand_inert_blocks_preserves_inline_prose_citation():
    prose = "Please review the analysis in (ref: ib_spec42) before proceeding."
    expanded = expand_inert_blocks(
        prose,
        blocks_by_id={"ib_spec42": "body"},
        full_blocks_by_id={"ib_spec42": "full block"},
    )
    assert expanded == prose


def test_expand_inert_blocks_nested_and_cycles():
    # Nested expansion
    nested_a_body = "Line A\n```text block_id=ib_B\n(ref: ib_B)\n```"
    blocks = {
        "ib_A": nested_a_body,
        "ib_B": "Line B from nested block",
    }
    content = "```text block_id=ib_A\n(ref: ib_A)\n```"
    expanded = expand_inert_blocks(content, blocks)
    assert "Line A" in expanded
    assert "Line B from nested block" in expanded

    # Cycle protection
    blocks_cycle = {
        "ib_C": "```text block_id=ib_D\n(ref: ib_D)\n```",
        "ib_D": "```text block_id=ib_C\n(ref: ib_C)\n```",
    }
    content_cycle = "```text block_id=ib_C\n(ref: ib_C)\n```"
    # Must terminate and not raise RecursionError
    expanded_cycle = expand_inert_blocks(content_cycle, blocks_cycle)
    assert "ib_C" in expanded_cycle
    assert "ib_D" in expanded_cycle


def test_expand_inert_blocks_bounded_slice_notation(tmp_path):
    block_body = "line 1\nline 2\nline 3\nline 4\nline 5\n"
    full_block = f"```python toas-output kind=result block_id=ib_src\n{block_body}```"
    blocks = {"ib_src": block_body}
    full_blocks = {"ib_src": full_block}

    # 1. Parens slice ref: (ref: ib_src:2-4)
    ref_parens = "(ref: ib_src:2-4)"
    expanded_parens = expand_inert_blocks(ref_parens, blocks, full_blocks, workspace_root=tmp_path)
    assert "path=ib_src line_start=2 line_end=4" in expanded_parens
    assert "line 2\nline 3\nline 4\n" in expanded_parens
    assert "line 1" not in expanded_parens
    assert "line 5" not in expanded_parens

    # 2. Prefixed slice ref: ref: ib_src:2-4
    ref_prefix = "ref: ib_src:2-4"
    expanded_prefix = expand_inert_blocks(ref_prefix, blocks, full_blocks, workspace_root=tmp_path)
    assert "path=ib_src line_start=2 line_end=4" in expanded_prefix
    assert "line 2\nline 3\nline 4\n" in expanded_prefix

    # 3. Direct slice ref: ib_src:2-4
    ref_direct = "ib_src:2-4"
    expanded_direct = expand_inert_blocks(ref_direct, blocks, full_blocks, workspace_root=tmp_path)
    assert "path=ib_src line_start=2 line_end=4" in expanded_direct
    assert "line 2\nline 3\nline 4\n" in expanded_direct

    # 4. File-backed slice: sample.py:2-3
    sample_file = tmp_path / "sample.py"
    sample_file.write_text("print(1)\nprint(2)\nprint(3)\nprint(4)\n", encoding="utf-8")

    ref_file = "(ref: sample.py:2-3)"
    expanded_file = expand_inert_blocks(ref_file, {}, {}, workspace_root=tmp_path)
    assert "path=sample.py line_start=2 line_end=3" in expanded_file
    assert "```python" in expanded_file
    assert "print(2)\nprint(3)\n" in expanded_file
    assert "print(1)" not in expanded_file

    # 5. Scratch file fallback for ib_... when not in blocks_by_id
    scratch_dir = tmp_path / ".toas" / "scratch"
    scratch_dir.mkdir(parents=True)
    scratch_file = scratch_dir / "ib_from_scratch.txt"
    scratch_file.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    ref_scratch = "ib_from_scratch:2-3"
    expanded_scratch = expand_inert_blocks(ref_scratch, {}, {}, workspace_root=tmp_path)
    assert "path=ib_from_scratch line_start=2 line_end=3" in expanded_scratch
    assert "beta\ngamma\n" in expanded_scratch

    # 6. Fenced block containing slice ref
    fenced_slice = "```text block_id=ib_src\n(ref: ib_src:1-2)\n```"
    expanded_fenced = expand_inert_blocks(
        fenced_slice, blocks, full_blocks, workspace_root=tmp_path
    )
    assert "line 1\nline 2\n" in expanded_fenced

    # 7. Out of range / fail-soft
    ref_out_of_range = "ib_src:20-30"
    expanded_out_of_range = expand_inert_blocks(
        ref_out_of_range, blocks, full_blocks, workspace_root=tmp_path
    )
    assert "path=ib_src line_start=20 line_end=30" in expanded_out_of_range

    ref_missing = "missing_file.py:1-5"
    assert expand_inert_blocks(ref_missing, {}, {}, workspace_root=tmp_path) == ref_missing
    scratch_file.unlink()
    assert expand_inert_blocks(ref_scratch, {}, {}, workspace_root=tmp_path) == ref_scratch

    # File without slice: (ref: sample.py)
    expanded_whole_file = expand_inert_blocks("(ref: sample.py)", {}, {}, workspace_root=tmp_path)
    assert "print(1)" in expanded_whole_file

    # Absolute workspace path normalizes to workspace-relative path=
    expanded_abs = expand_inert_blocks(f"(ref: {sample_file}:2-3)", {}, {}, workspace_root=tmp_path)
    assert (
        "```python toas-output kind=file source=workspace potency=inert path=sample.py line_start=2 line_end=3 block_id="
        in expanded_abs
    )

    # Ranged kind=file blocks (with line_start/line_end, not spill lines=) condense and expand cleanly,
    # and legacy block_ids emitted with old path=sample.py:2-3 headers remain resolvable.
    legacy_header_block = (
        "```python toas-output kind=file source=workspace potency=inert path=sample.py:2-3 block_id=ib_legacy1234\n"
        "print(2)\n"
        "print(3)\n"
        "```"
    )
    ranged_block = (
        "```python toas-output kind=file source=workspace potency=inert path=sample.py line_start=2 line_end=3 block_id=ib_ranged1234\n"
        "print(2)\n"
        "print(3)\n"
        "```"
    )
    spill_preview = (
        '```python toas-output kind=file block_id=ib_spill1234 path=".toas/scratch/ib_spill1234.txt" lines=1..40 of 140 mode=head\n'
        "preview\n"
        "```"
    )
    condensed = condense_inert_blocks(f"{ranged_block}\n{spill_preview}")
    assert "block_id=ib_ranged1234\n(ref: ib_ranged1234)\n```" in condensed
    assert "lines=1..40 of 140 mode=head\npreview\n```" in condensed

    legacy_by_id = extract_inert_blocks_by_id(f"{legacy_header_block}\n{ranged_block}")
    reexpanded = expand_inert_blocks(
        f"{condensed}\n(ref: ib_legacy1234)", legacy_by_id, workspace_root=tmp_path
    )
    assert "print(2)\nprint(3)" in reexpanded
    assert "lines=1..40 of 140 mode=head\npreview\n```" in reexpanded


def test_build_state_step_packet_observation_ephemerality_and_bounded_persistence(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"kind": "state_observation", "observation": {"text": "observed"}}\n',
        encoding="utf-8",
    )

    sample_file = tmp_path / "core.py"
    sample_file.write_text("def fn_a():\n    pass\ndef fn_b():\n    return 42\n", encoding="utf-8")

    state = {
        "notes": [
            "Observations are ephemeral: noted fact here",
        ],
        "artifacts": {
            "fn_slice": "core.py:3-4",
            "dict_ref": {"ref": "core.py:1-2"},
        },
    }

    packet = build_state_step_packet(
        events_path=events_path,
        state=state,
        observation={"text": "observed"},
    )

    # 1. State instructions declare observation ephemerality and persistence strategies
    assert "Observation Ephemerality and Persistence:" in packet["instructions"]
    assert "strictly single-turn ephemeral" in packet["instructions"]
    assert "state.notes" in packet["instructions"]
    assert "state.artifacts" in packet["instructions"]
    assert "500 lines" in packet["instructions"]

    # 2. Bounded slice references in state artifacts are expanded into model input
    expanded_state = packet["state"]
    assert "def fn_b():\n    return 42" in expanded_state["artifacts"]["fn_slice"]
    assert "path=core.py line_start=3 line_end=4" in expanded_state["artifacts"]["fn_slice"]
    assert "def fn_a():\n    pass" in expanded_state["artifacts"]["dict_ref"]
    assert "path=core.py line_start=1 line_end=2" in expanded_state["artifacts"]["dict_ref"]


def test_reconcile_state_lineage_and_materialize(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.touch()

    transcript_turns = [
        {"role": "user", "content": "hello"},
        {"role": "state", "content": "state: {goal: step1}"},
    ]

    # Empty history: everything up to state_index=1 is unmaterialized
    recon = reconcile_state_lineage(
        events=[],
        transcript_turns=transcript_turns,
        state_index=1,
    )
    assert recon.lcp == 0
    assert recon.best_head_id is None
    assert len(recon.unmaterialized_turns) == 2
    assert recon.parent_id is None

    # Materialize them
    materialized = materialize_state_turns(
        events_path=events_path,
        unmaterialized_turns=recon.unmaterialized_turns,
        parent_id=recon.parent_id,
    )
    assert len(materialized) == 2
    assert materialized[0]["role"] == "user"
    assert materialized[1]["role"] == "state"
    assert materialized[1]["parent"] == materialized[0]["id"]

    # Reconcile again with the newly written events: 100% LCP match
    from toas.graph import read_log

    new_events = read_log(str(events_path))
    recon2 = reconcile_state_lineage(
        events=new_events,
        transcript_turns=transcript_turns,
        state_index=1,
    )
    assert recon2.lcp == 2
    assert recon2.unmaterialized_turns == []
    assert recon2.parent_id == materialized[1]["id"]


def test_find_lineage_state_snapshot_respects_branch_lineage(tmp_path):
    events_path = tmp_path / "events.jsonl"
    from toas.graph import append_state_step_records

    # Branch A: state_snapshot st_a linked to message n1
    # Branch B: state_snapshot st_b linked to message n2 (appended later)
    records = [
        {
            "kind": "state_snapshot",
            "transition_id": "st_a",
            "state": {"goal": "branch_a"},
            "message_id": "n1",
        },
        {
            "kind": "state_snapshot",
            "transition_id": "st_b",
            "state": {"goal": "branch_b"},
            "message_id": "n2",
        },
    ]
    append_state_step_records(str(events_path), records)

    # Lineage specifying branch A must find branch A's snapshot, not branch B
    lineage_a = [{"id": "n1", "role": "state", "content": "state: {goal: branch_a}"}]
    snap = find_lineage_state_snapshot(
        events_path=events_path,
        lineage=lineage_a,
    )
    assert snap is not None
    assert snap["state"] == {"goal": "branch_a"}


def test_user_result_and_input_observations_separation():
    turns = [
        {"role": "user", "content": "Here is my request.\n\n## RESULT\n\noutput block 1"},
        {"role": "user", "content": "## RESULT\n\noutput block 2\n\n## RESULT\n\noutput block 3"},
        {"role": "user", "content": "Just a user message."},
    ]
    inputs = _user_input_observations(turns)
    results = _user_result_observations(turns)

    assert inputs == [
        {"content": "Here is my request."},
        {"content": "Just a user message."},
    ]
    assert results == [
        "output block 1",
        "output block 2",
        "output block 3",
    ]


def test_reconcile_tool_outcomes_truncation_and_deletion():
    prior_outcomes = [
        {
            "index": 0,
            "status": "completed",
            "result": [
                {"role": "result", "content": "original 5000 lines", "projection_lane": "user"}
            ],
            "source": "model",
        },
        {
            "index": 1,
            "status": "completed",
            "result": [
                {"role": "result", "content": "second tool result", "projection_lane": "user"}
            ],
            "source": "model",
        },
    ]

    # Truncate first result, keep second
    reconciled = _reconcile_tool_outcomes(prior_outcomes, ["[TRUNCATED]", "second tool result"])
    assert len(reconciled) == 2
    assert reconciled[0]["result"][0]["content"] == "[TRUNCATED]"
    assert reconciled[0]["status"] == "completed"
    assert reconciled[1]["result"][0]["content"] == "second tool result"

    # Delete second result (only 1 result in transcript)
    reconciled_deleted_second = _reconcile_tool_outcomes(prior_outcomes, ["[TRUNCATED]"])
    assert len(reconciled_deleted_second) == 1
    assert reconciled_deleted_second[0]["result"][0]["content"] == "[TRUNCATED]"

    # Delete all results
    assert _reconcile_tool_outcomes(prior_outcomes, []) == []


def test_build_state_step_packet_transcript_supremacy_over_history(tmp_path):
    events = tmp_path / "events.jsonl"
    events.touch()
    # Write completed transition and tool result in events.jsonl
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_test1",
                "status": "completed",
                "source": "model",
            },
            {
                "kind": "state_tool_result",
                "transition_id": "st_test1",
                "index": 0,
                "status": "completed",
                "result": [
                    {
                        "role": "result",
                        "content": "untruncated original 1000 lines",
                        "projection_lane": "user",
                    }
                ],
                "source": "model",
            },
        ],
    )

    # 1. Transcript has truncated result
    session_text_truncated = (
        "## TOAS:STATE/1\n\nstate: {goal: test}\n\n"
        "## TOAS:USER\n\n## RESULT\n\n[TRUNCATED BY OPERATOR]\n"
    )
    packet_truncated = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=session_text_truncated,
    )
    outcomes = packet_truncated["observation"]["tool_outcomes"]
    assert len(outcomes) == 1
    assert outcomes[0]["result"][0]["content"] == "[TRUNCATED BY OPERATOR]"
    assert "1000 lines" not in outcomes[0]["result"][0]["content"]

    # 2. Transcript has deleted result (no RESULT blocks after STATE)
    session_text_deleted = (
        "## TOAS:STATE/1\n\nstate: {goal: test}\n\n## TOAS:USER\n\nI removed the tool output.\n"
    )
    packet_deleted = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=session_text_deleted,
    )
    assert packet_deleted["observation"]["tool_outcomes"] == []

    # 3. Fallback when session_text is None (programmatic test mode)
    packet_fallback = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=None,
    )
    fallback_outcomes = packet_fallback["observation"]["tool_outcomes"]
    assert len(fallback_outcomes) == 1
    assert fallback_outcomes[0]["result"][0]["content"] == "untruncated original 1000 lines"


def test_build_state_step_packet_inert_blocks_prefer_session_text(tmp_path):
    events = tmp_path / "events.jsonl"
    events.touch()
    # Write old inert block in events.jsonl
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_tool_result",
                "transition_id": "st_old",
                "index": 0,
                "status": "completed",
                "result": [
                    {
                        "role": "result",
                        "content": (
                            "````markdown toas-output kind=file block_id=ib_mod123\n"
                            "OLD 5000 LINES\n"
                            "````"
                        ),
                        "projection_lane": "user",
                    }
                ],
            }
        ],
    )

    # In session_text, the operator modified the inert block body
    session_text = (
        "## TOAS:STATE/1\n\nstate: {goal: test}\n\n"
        "## TOAS:USER\n\n"
        "## RESULT\n\n"
        "````markdown toas-output kind=file block_id=ib_mod123\n"
        "EDITED 2 LINES\n"
        "````\n"
    )
    packet = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=session_text,
    )
    outcomes = packet["observation"]["tool_outcomes"]
    assert len(outcomes) == 1
    content = outcomes[0]["result"][0]["content"]
    assert "EDITED 2 LINES" in content
    assert "OLD 5000 LINES" not in content


def test_build_state_step_packet_strips_internal_payload_from_result_nodes(tmp_path):
    events = tmp_path / "events.jsonl"
    events.touch()
    # Write a tool result with a large internal payload into events.jsonl
    raw_payload = {"structure": [{"symbol": f"sym_{i}"} for i in range(500)], "ok": True}
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_p1",
                "status": "completed",
                "source": "model",
            },
            {
                "kind": "state_tool_result",
                "transition_id": "st_p1",
                "index": 0,
                "status": "completed",
                "result": [
                    {
                        "role": "result",
                        "content": "Rendered summary text.",
                        "projection_lane": "user",
                        "origin_role": "tool",
                        "origin_kind": "tool",
                        "payload": raw_payload,
                    }
                ],
                "source": "model",
            },
        ],
    )

    # 1. Direct packet build without transcript (fallback)
    packet_direct = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
    )
    node_direct = packet_direct["observation"]["tool_outcomes"][0]["result"][0]
    assert "payload" not in node_direct
    assert node_direct["content"] == "Rendered summary text."
    assert node_direct["role"] == "result"
    assert node_direct["projection_lane"] == "user"

    # 2. Packet build with operator-truncated transcript
    session_text = (
        "## TOAS:STATE/1\n\nstate: {goal: test}\n\n"
        "## TOAS:USER\n\n## RESULT\n\nTruncated operator text.\n"
    )
    packet_transcript = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=session_text,
    )
    node_transcript = packet_transcript["observation"]["tool_outcomes"][0]["result"][0]
    assert "payload" not in node_transcript
    assert node_transcript["content"] == "Truncated operator text."

    # 3. Durable records in events.jsonl still retain the full payload
    records = read_log(str(events))
    tool_results = [r for r in records if r.get("kind") == "state_tool_result"]
    assert len(tool_results) == 1
    assert "payload" in tool_results[0]["result"][0]
    assert len(tool_results[0]["result"][0]["payload"]["structure"]) == 500


def test_spilled_tool_result_in_state_step_packet_projection(tmp_path):
    events = tmp_path / "events.jsonl"
    preview_body = "\n".join(f"symbol_{i}" for i in range(1, 31))
    spilled_content = (
        "[OK] get_structure: found 100 symbols\n"
        "Output exceeded threshold (10 KB, 100 lines); spilled to `.toas/scratch/ib_12345.txt`.\n\n"
        '```text toas-output kind=result block_id=ib_12345 path=".toas/scratch/ib_12345.txt" lines=1..30 of 100 mode=head\n'
        f"{preview_body}\n"
        "```\n"
        '[70 lines remaining. Inspect with `read_file`, `grep`, or script via path=".toas/scratch/ib_12345.txt"]'
    )
    raw_payload = {
        "tool_name": "get_structure",
        "ok": True,
        "symbols": [f"symbol_{i}" for i in range(1, 101)],
    }

    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_spill",
                "status": "completed",
                "source": "model",
            },
            {
                "kind": "state_tool_result",
                "transition_id": "st_spill",
                "index": 0,
                "status": "completed",
                "result": [
                    {
                        "role": "result",
                        "content": spilled_content,
                        "projection_lane": "user",
                        "origin_role": "tool",
                        "origin_kind": "tool",
                        "payload": raw_payload,
                    }
                ],
                "source": "model",
            },
        ],
    )

    # 1. Direct packet build without transcript preserves bounded preview without re-expansion
    packet_direct = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
    )
    node_direct = packet_direct["observation"]["tool_outcomes"][0]["result"][0]
    assert "payload" not in node_direct
    assert node_direct["content"] == spilled_content
    assert "lines=1..30 of 100" in node_direct["content"]
    assert "symbol_31" not in node_direct["content"]

    # 2. Transcript with spilled preview preserves bounded preview in packet
    session_text = (
        "## TOAS:STATE/1\n\nstate: {goal: test}\n\n"
        f"## TOAS:USER\n\n## RESULT\n\n{spilled_content}\n"
    )
    packet_transcript = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=session_text,
    )
    node_transcript = packet_transcript["observation"]["tool_outcomes"][0]["result"][0]
    assert "payload" not in node_transcript
    assert node_transcript["content"] == spilled_content
    assert "symbol_31" not in node_transcript["content"]

    # 3. Operator edits to the preview are authoritative
    edited_session_text = (
        "## TOAS:STATE/1\n\nstate: {goal: test}\n\n"
        "## TOAS:USER\n\n## RESULT\n\n[OK] get_structure: manually narrowed to symbol_1\n"
    )
    packet_edited = build_state_step_packet(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        session_text=edited_session_text,
    )
    node_edited = packet_edited["observation"]["tool_outcomes"][0]["result"][0]
    assert node_edited["content"] == "[OK] get_structure: manually narrowed to symbol_1"


def test_normalize_projection_spec():
    from toas.runtime.state_step import normalize_projection_spec

    # defaults
    assert normalize_projection_spec() == ("all", "none")

    # aliases
    assert normalize_projection_spec(alias="snapshots") == ("all", "none")
    assert normalize_projection_spec(alias="redundant") == ("all", "step")
    assert normalize_projection_spec(alias="diffs") == ("anchor", "step")
    assert normalize_projection_spec(alias="milestones") == ("key", "cumulative")
    assert normalize_projection_spec(alias="delta") == ("anchor", "cumulative")

    # explicit values
    assert normalize_projection_spec(snapshots="key", diffs="step") == ("key", "step")
    assert normalize_projection_spec(snapshots="anchor", diffs="cumulative") == (
        "anchor",
        "cumulative",
    )

    # invalid alias
    with pytest.raises(ValueError, match="unknown projection alias"):
        normalize_projection_spec(alias="invalid_alias")

    # invalid snapshots
    with pytest.raises(ValueError, match="invalid snapshots value"):
        normalize_projection_spec(snapshots="bogus")

    # invalid diffs
    with pytest.raises(ValueError, match="invalid diffs value"):
        normalize_projection_spec(diffs="bogus")


def test_cartesian_state_projections_all_cells(tmp_path):
    from toas.runtime.state_step import (
        StateHistoryPoint,
        extract_state_history_points,
        project_state_history_points,
        project_state_transcript,
        read_state_key_designations,
        read_state_projection_selection,
        write_state_key_designations,
        write_state_projection_selection,
    )

    points = [
        StateHistoryPoint(handle="alpha", state={"step": 0, "status": "init"}, is_key=True),
        StateHistoryPoint(handle="bravo", state={"step": 1, "status": "progress"}, is_key=False),
        StateHistoryPoint(handle="charlie", state={"step": 2, "status": "milestone"}, is_key=True),
        StateHistoryPoint(handle="delta", state={"step": 3, "status": "frontier"}, is_key=False),
    ]

    # Empty points
    assert project_state_history_points([]) == []

    # 1. Pure Snapshots (all, none)
    snap_turns = project_state_history_points(points, snapshots="all", diffs="none")
    assert len(snap_turns) == 4
    assert [t["marker"] for t in snap_turns] == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE [[bravo]]",
        "## TOAS:STATE [[charlie]] [key:true]",
        "## TOAS:STATE [[delta]]",
    ]

    # 2. Full Alternating Redundancy (all, step)
    redundant_turns = project_state_history_points(points, snapshots="all", diffs="step")
    assert len(redundant_turns) == 7
    markers = [t["marker"] for t in redundant_turns]
    assert markers == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE-DIFF [[alpha->bravo]]",
        "## TOAS:STATE [[bravo]]",
        "## TOAS:STATE-DIFF [[bravo->charlie]]",
        "## TOAS:STATE [[charlie]] [key:true]",
        "## TOAS:STATE-DIFF [[charlie->delta]]",
        "## TOAS:STATE [[delta]]",
    ]
    assert "status: progress" in redundant_turns[1]["content"]

    # 3. Anchor + All Diffs (anchor, step)
    diffs_turns = project_state_history_points(points, snapshots="anchor", diffs="step")
    assert len(diffs_turns) == 4
    assert [t["marker"] for t in diffs_turns] == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE-DIFF [[alpha->bravo]]",
        "## TOAS:STATE-DIFF [[bravo->charlie]]",
        "## TOAS:STATE-DIFF [[charlie->delta]]",
    ]

    # 4. Total Run Delta (anchor, cumulative)
    delta_turns = project_state_history_points(points, snapshots="anchor", diffs="cumulative")
    assert len(delta_turns) == 2
    assert [t["marker"] for t in delta_turns] == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE-DIFF [[alpha->delta]]",
    ]
    assert "status: frontier" in delta_turns[1]["content"]

    # 5. Genesis Anchor Only (anchor, none)
    anchor_only = project_state_history_points(points, snapshots="anchor", diffs="none")
    assert len(anchor_only) == 1
    assert anchor_only[0]["marker"] == "## TOAS:STATE [[alpha]] [key:true]"

    # 6. Key Milestones Only (key, none)
    key_only = project_state_history_points(points, snapshots="key", diffs="none")
    assert len(key_only) == 2
    assert [t["marker"] for t in key_only] == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE [[charlie]] [key:true]",
    ]

    # 7. Key States + Step Diffs (key, step)
    key_step = project_state_history_points(points, snapshots="key", diffs="step")
    assert len(key_step) == 5
    assert [t["marker"] for t in key_step] == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE-DIFF [[alpha->bravo]]",
        "## TOAS:STATE-DIFF [[bravo->charlie]]",
        "## TOAS:STATE [[charlie]] [key:true]",
        "## TOAS:STATE-DIFF [[charlie->delta]]",
    ]

    # 8. Key States + Cumulative Diffs (key, cumulative / milestones)
    key_cumul = project_state_history_points(points, snapshots="key", diffs="cumulative")
    assert len(key_cumul) == 4
    assert [t["marker"] for t in key_cumul] == [
        "## TOAS:STATE [[alpha]] [key:true]",
        "## TOAS:STATE-DIFF [[alpha->charlie]]",
        "## TOAS:STATE [[charlie]] [key:true]",
        "## TOAS:STATE-DIFF [[charlie->delta]]",
    ]

    # 9. All + Cumulative (same as redundant)
    all_cumul = project_state_history_points(points, snapshots="all", diffs="cumulative")
    assert len(all_cumul) == len(redundant_turns)

    # Transcript round-trip with prefix and suffix turns
    transcript_text = (
        "## TOAS:SYSTEM\n\nSystem instructions.\n\n"
        "## TOAS:STATE [[alpha]] [key:true]\n\nstate:\n  step: 0\n  status: init\n\n"
        "## TOAS:STATE [[bravo]]\n\nstate:\n  step: 1\n  status: progress\n\n"
        "## TOAS:STATE [[charlie]] [key:true]\n\nstate:\n  step: 2\n  status: milestone\n\n"
        "## TOAS:USER\n\nContinue.\n"
    )
    # Project to milestones
    projected = project_state_transcript(transcript_text, alias="milestones")
    assert "## TOAS:SYSTEM" in projected
    assert "## TOAS:STATE-DIFF [[alpha->charlie]]" in projected
    assert "## TOAS:STATE [[charlie]] [key:true]" in projected
    assert "## TOAS:USER\n\nContinue." in projected
    assert "## TOAS:STATE [[bravo]]" not in projected

    # Project to delta
    projected_delta = project_state_transcript(transcript_text, alias="delta")
    assert "## TOAS:STATE-DIFF [[alpha->charlie]]" in projected_delta
    assert "## TOAS:STATE [[charlie]]" not in projected_delta

    # Project with no state turns
    non_state = "## TOAS:USER\n\nHello\n"
    assert project_state_transcript(non_state, alias="redundant") == "## TOAS:USER\n\nHello\n"

    # Durable projection selection
    events_file = tmp_path / "events.jsonl"
    events_file.touch()
    assert read_state_projection_selection(events_file) is None
    write_state_projection_selection(events_file, alias="redundant")
    assert read_state_projection_selection(events_file) == ("all", "step")

    # Re-reading with recorded selection in project_state_transcript
    projected_recorded = project_state_transcript(transcript_text, events_path=events_file)
    assert "## TOAS:STATE-DIFF [[alpha->bravo]]" in projected_recorded

    # Durable key designations
    assert read_state_key_designations(events_file) == {}
    write_state_key_designations(events_file, {"bravo": True, "charlie": False})
    read_keys = read_state_key_designations(events_file)
    assert read_keys["bravo"] is True
    assert read_keys["charlie"] is False

    # Extract state history points with durable keys
    turns_extracted = [
        {"role": "state", "content": "state: {step: 0}", "marker": "## TOAS:STATE [[alpha]]"},
        {"role": "state", "content": "state: {step: 1}", "marker": "## TOAS:STATE [[bravo]]"},
        {
            "role": "state-diff",
            "content": "state_patch: {step: 2}",
            "marker": "## TOAS:STATE-DIFF [[bravo->charlie]]",
        },
    ]
    extracted_pts = extract_state_history_points(turns_extracted, events_path=events_file)
    assert extracted_pts[0].is_key is True  # genesis is always key
    assert extracted_pts[1].is_key is True  # from durable key designation
    assert extracted_pts[2].is_key is False  # from durable key designation


def test_sync_directive_and_step_execution(tmp_path):
    from types import SimpleNamespace

    from toas import cli_state_step
    from toas.runtime.state_step import parse_sync_directive, read_state_key_designations
    from toas.runtime.step_options import StateSessionFiles, StateStepRequest, StateTurnHints
    from toas.transcript import parse_transcript

    # 1. parse_sync_directive
    turns = [
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "/sync\nextra instruction"},
    ]
    found, cleaned = parse_sync_directive(turns)
    assert found is True
    assert cleaned[1]["content"] == "extra instruction"

    # with non-user turn or non-string
    non_user_turns = [{"role": "system", "content": "sys"}, {"role": "user", "content": 123}]
    f2, c2 = parse_sync_directive(non_user_turns)
    assert f2 is False

    # 2. execute sync via run_state_step
    events = tmp_path / "events.jsonl"
    events.touch()
    session = tmp_path / "session.md"
    session_text = (
        "## TOAS:STATE [[alpha]]\n\nstate:\n  goal: start\n\n"
        "## TOAS:STATE [[bravo]] [key:true]\n\nstate:\n  goal: middle\n\n"
        "## TOAS:USER\n\n/sync\n"
    )
    session.write_text(session_text)
    transcript_turns = parse_transcript(session_text)

    cli_state_step.run_state_step(
        StateStepRequest(
            deps=SimpleNamespace(),
            files=StateSessionFiles(events, session, session_text, "\n"),
            events=[],
        ),
        StateTurnHints(
            turns=transcript_turns,
            state_index=1,
            parsed_turn={"turn_type": "state", "state": {"goal": "middle"}, "observation": None},
        ),
    )
    # Check that keys were durably recorded without inference
    keys = read_state_key_designations(events)
    assert keys["alpha"] is True  # genesis
    assert keys["bravo"] is True

    # 3. edge coverage for extract_state_history_points and parse_sync_directive
    user_no_directive = [{"role": "user", "content": "plain text"}]
    f3, c3 = parse_sync_directive(user_no_directive)
    assert f3 is False
    assert c3[0]["content"] == "plain text"

    from toas.runtime.state_step import extract_state_history_points

    edge_turns = [
        {"role": "user", "content": "skip me"},
        {"role": "state", "content": "state: {step: 0}", "marker": "## TOAS:STATE [[alpha]]"},
        {
            "role": "state-diff",
            "content": "state_patch: {step: 1}",
            "marker": "## TOAS:STATE-DIFF [[alpha->bravo]]",
        },
        {
            "role": "state",
            "content": "state: {step: 1}\ninstructions: do something\npending_tools: []\nobservation: obs_1\noutcome: continue\nreport: rep_1",
            "marker": "## TOAS:STATE [[bravo]]",
        },
        {
            "role": "state-diff",
            "content": "state_patch: {step: 2}\noutcome: complete\nreport: rep_2",
            "marker": "## TOAS:STATE-DIFF [[bravo->bravo]]",
        },
    ]
    edge_pts = extract_state_history_points(edge_turns)
    assert len(edge_pts) == 2
    assert edge_pts[1].instructions == "do something"
    assert edge_pts[1].pending_tools == []
    assert edge_pts[1].observation == "obs_1"
    assert edge_pts[1].state == {"step": 2}
    assert edge_pts[1].outcome == "complete"
    assert edge_pts[1].report == "rep_2"


def test_step_state_emits_tool_lifecycle_stream_events(tmp_path):
    from toas.runtime.tool_stream_context import tool_stream_emitter

    events = []

    def _emitter(event_type, payload):
        events.append((event_type, payload))

    events_path = tmp_path / "events.jsonl"
    step_state(
        events_path=events_path,
        state={"goal": "work"},
        observation=None,
        generate=lambda _: {
            "content": (
                '```json\n{"state_patch":{},"tool_calls":['
                '{"tool_name":"read_file","args":{"path":"a.txt"}},'
                '{"tool_name":"write_file","args":{"path":"b.txt"}}]}\n```'
            )
        },
        execute_call=lambda _: None,
        message_id="msg-1",
    )

    def _execute(call):
        return {"tool_name": call.get("tool_name"), "ok": True}

    with tool_stream_emitter(_emitter):
        result = step_state(
            events_path=events_path,
            state={"goal": "work"},
            observation=None,
            generate=lambda _: None,
            execute_call=_execute,
        )

    assert result["status"] == "completed"
    assert events == [
        ("tool_start", {"operation": "read_file", "index": 1, "total": 2}),
        ("tool_done", {"operation": "read_file", "ok": True, "index": 1, "total": 2}),
        ("tool_start", {"operation": "write_file", "index": 2, "total": 2}),
        ("tool_done", {"operation": "write_file", "ok": True, "index": 2, "total": 2}),
    ]


def test_state_step_packet_includes_tool_argument_definitions(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.touch()
    packet = build_state_step_packet(
        events_path=events_path,
        state={"goal": "inspect"},
        observation={"info": "started"},
    )
    tools = packet["tools"]
    assert "available" in tools
    assert "definitions" in tools
    definitions = tools["definitions"]

    # Verify read_file definition
    assert "read_file" in definitions
    rf = definitions["read_file"]
    assert rf["required_args"] == ["path"]
    assert "start_line" in rf["optional_args"]
    assert "read UTF-8" in rf["description"]

    # Verify write_file definition
    assert "write_file" in definitions
    wf = definitions["write_file"]
    assert wf["required_args"] == ["path", "content"]
    assert "append" in wf["optional_args"]
    assert "force" in wf["optional_args"]
    assert "append=false" in wf["default_args"]

    # Verify search definition
    assert "search" in definitions
    srch = definitions["search"]
    assert srch["required_args"] == ["query"]
    assert "limit" in srch["optional_args"]
    assert any("limit=20" in d for d in srch["default_args"])

    # Verify instructions reference tool argument definitions
    assert "argument definitions" in packet["instructions"]


def test_default_protocol_structure():
    from toas.runtime.state_step import STATE_INSTRUCTIONS, default_protocol
    from toas.tools import REGISTRY

    proto = default_protocol()
    assert proto["instructions"] == STATE_INSTRUCTIONS
    assert proto["schema"] == {
        "state_patch": "object",
        "tool_calls": [
            {
                "tool_name": "string",
                "args": "object",
                "label": "string (optional)",
                "target": "string (optional)",
            }
        ],
        "continue_on_error": "boolean (optional)",
        "outcome": ["continue", "complete"],
        "report": "string",
    }
    assert proto["tools"]["available"] == sorted(REGISTRY)
    assert set(proto["tools"]["definitions"].keys()) == set(REGISTRY.keys())
    assert "TOAS batch calls" in proto["tools"]["protocol"]


def test_parse_and_render_state_turn_protocol():
    from toas.runtime.state_step import parse_state_turn, render_state_turn

    # String protocol
    rendered = render_state_turn({"goal": "g"}, protocol="toas.state-step/1")
    assert "protocol: toas.state-step/1" in rendered
    parsed = parse_state_turn(rendered)
    assert parsed["protocol"] == "toas.state-step/1"

    # Mapping protocol with multiline instructions
    proto = {"ref": "STATE/1", "instructions": "Line 1\nLine 2\n"}
    rendered_map = render_state_turn({"goal": "g"}, protocol=proto)
    assert "protocol:" in rendered_map
    assert "ref: STATE/1" in rendered_map
    assert "instructions: |" in rendered_map
    parsed_map = parse_state_turn(rendered_map)
    assert parsed_map["protocol"]["ref"] == "STATE/1"
    assert parsed_map["protocol"]["instructions"] == "Line 1\nLine 2\n"

    # Forgiving unquoted (ref: ...) normalization
    forgiving_text = "## TOAS:STATE/2\n\nprotocol: (ref: STATE/1)\nstate: {goal: g}\n"
    parsed_forgiving = parse_state_turn(forgiving_text)
    assert parsed_forgiving["protocol"] == {"ref": "STATE/1"}


def test_parse_state_turn_protocol_validation_errors():
    from toas.runtime.state_step import parse_state_turn

    cases = [
        ("protocol: 123\nstate: {}", "state turn protocol must be a string or mapping"),
        ("protocol: {instructions: 123}\nstate: {}", "protocol instructions must be a string"),
        ("protocol: {handle: 123}\nstate: {}", "protocol handle must be a string"),
        (
            "protocol: {instructions_ref: 123}\nstate: {}",
            "protocol instructions_ref must be a string",
        ),
        ("protocol: {ref: 123}\nstate: {}", "protocol ref must be a string"),
        ("protocol: {schema: 123}\nstate: {}", "protocol schema must be a mapping"),
        ("protocol: {tools: 123}\nstate: {}", "protocol tools must be a list or mapping"),
    ]
    for text, match in cases:
        with pytest.raises(ValueError, match=match):
            parse_state_turn("## TOAS:STATE/1\n\n" + text)


def test_resolve_state_turn_protocol_handles_and_assets():
    from toas.runtime.state_step import default_protocol, resolve_state_turn_protocol

    base = default_protocol()
    assert resolve_state_turn_protocol(None) == base
    assert resolve_state_turn_protocol("toas.state-step/1") == base
    assert resolve_state_turn_protocol("default") == base
    assert resolve_state_turn_protocol("(ref: toas.state-step/1)") == base
    assert resolve_state_turn_protocol("ref: default") == base

    # Missing turns
    with pytest.raises(ValueError, match="without transcript turns"):
        resolve_state_turn_protocol("STATE/1", turns=None)

    turns = [
        {
            "role": "state",
            "content": "protocol: toas.state-step/1\nstate: {}",
            "marker": "## TOAS:STATE/1",
        },
        {
            "role": "state",
            "content": "protocol:\n  ref: STATE/1\nstate: {}",
            "marker": "## TOAS:STATE/2",
        },
    ]
    resolved = resolve_state_turn_protocol("STATE/2", turns=turns)
    assert resolved == base

    # Circular reference detection
    cycle_turns = [
        {
            "role": "state",
            "content": "protocol:\n  ref: STATE/2\nstate: {}",
            "marker": "## TOAS:STATE/1",
        },
        {
            "role": "state",
            "content": "protocol:\n  ref: STATE/1\nstate: {}",
            "marker": "## TOAS:STATE/2",
        },
    ]
    with pytest.raises(ValueError, match="circular protocol reference detected: 'STATE/1'"):
        resolve_state_turn_protocol("STATE/1", turns=cycle_turns)

    # Invalid target
    with pytest.raises(ValueError, match="invalid protocol specification"):
        resolve_state_turn_protocol(12345)


def test_resolve_state_turn_protocol_overlays():
    from toas.runtime.state_step import resolve_state_turn_protocol

    turns = [
        {
            "role": "state",
            "content": "protocol: toas.state-step/1\nstate: {}",
            "marker": "## TOAS:STATE/1",
        },
    ]

    # Overlay instructions and schema
    overlay = {
        "ref": "STATE/1",
        "instructions": "Custom instructions only",
        "schema": {"outcome": ["continue", "complete", "delegate"]},
        "custom_meta": 42,
    }
    resolved = resolve_state_turn_protocol(overlay, turns=turns)
    assert resolved["instructions"] == "Custom instructions only"
    assert resolved["schema"]["outcome"] == ["continue", "complete", "delegate"]
    assert resolved["schema"]["state_patch"] == "object"
    assert resolved["custom_meta"] == 42

    # Non-dict schema overlay replacement
    resolved_schema_raw = resolve_state_turn_protocol(
        {"ref": "STATE/1", "schema": "bare-schema"}, turns=turns
    )
    assert resolved_schema_raw["schema"] == "bare-schema"

    # Overlay tools as list
    tools_overlay = {
        "ref": "STATE/1",
        "tools": ["read_file", "shell"],
    }
    resolved_tools = resolve_state_turn_protocol(tools_overlay, turns=turns)
    assert resolved_tools["tools"]["available"] == ["read_file", "shell"]
    assert set(resolved_tools["tools"]["definitions"].keys()) == {"read_file", "shell"}

    # Overlay tools as dict
    tools_dict_overlay = {
        "ref": "STATE/1",
        "tools": {"policy": "strict"},
    }
    resolved_tools_dict = resolve_state_turn_protocol(tools_dict_overlay, turns=turns)
    assert resolved_tools_dict["tools"]["policy"] == "strict"

    # Overlay tools as scalar/other
    tools_scalar = {
        "ref": "STATE/1",
        "tools": "any_tool",
    }
    resolved_tools_scalar = resolve_state_turn_protocol(tools_scalar, turns=turns)
    assert resolved_tools_scalar["tools"] == "any_tool"

    # Overlay tools as list with unknown tool
    tools_unknown = resolve_state_turn_protocol(
        {"ref": "STATE/1", "tools": ["read_file", "unknown_tool"]}, turns=turns
    )
    assert tools_unknown["tools"]["available"] == ["read_file", "unknown_tool"]
    assert tools_unknown["tools"]["definitions"]["unknown_tool"]["description"] == "unknown_tool"

    # Overlay tools as dict with available and unknown tool
    tools_avail = resolve_state_turn_protocol(
        {"ref": "STATE/1", "tools": {"available": ["read_file", "unknown_avail"]}}, turns=turns
    )
    assert tools_avail["tools"]["available"] == ["read_file", "unknown_avail"]
    assert tools_avail["tools"]["definitions"]["unknown_avail"]["description"] == "unknown_avail"

    # Overlay tools as dict with definitions only
    tools_defs = resolve_state_turn_protocol(
        {
            "ref": "STATE/1",
            "tools": {"definitions": {"custom_def": {"description": "d", "required_args": []}}},
        },
        turns=turns,
    )
    assert tools_defs["tools"]["available"] == ["custom_def"]
    assert tools_defs["tools"]["definitions"]["custom_def"]["description"] == "d"

    # Overlay tools as tool map
    tools_map = resolve_state_turn_protocol(
        {"ref": "STATE/1", "tools": {"custom_map": {"description": "m", "required_args": ["x"]}}},
        turns=turns,
    )
    assert tools_map["tools"]["available"] == ["custom_map"]
    assert tools_map["tools"]["definitions"]["custom_map"]["required_args"] == ["x"]

    # Overlay without ref
    no_ref = {
        "instructions": "Direct custom",
        "schema": {"k": "v"},
        "tools": ["read_file"],
        "extra": True,
    }
    resolved_no_ref = resolve_state_turn_protocol(no_ref)
    assert resolved_no_ref["instructions"] == "Direct custom"
    assert resolved_no_ref["schema"]["k"] == "v"
    assert resolved_no_ref["tools"]["available"] == ["read_file"]
    assert resolved_no_ref["extra"] is True

    # Turn with top-level instructions and no protocol
    legacy_turn = {"role": "state", "content": "instructions: legacy custom\nstate: {}"}
    resolved_legacy = resolve_state_turn_protocol(legacy_turn)
    assert resolved_legacy["instructions"] == "legacy custom"

    # Turn with protocol and top-level instructions
    turn_with_proto_and_inst = {
        "role": "state",
        "content": "protocol: toas.state-step/1\ninstructions: top-level override\nstate: {}",
    }
    resolved_override = resolve_state_turn_protocol(turn_with_proto_and_inst)
    assert resolved_override["instructions"] == "top-level override"

    # Turn without protocol or instructions
    empty_turn = {"role": "state", "content": "state: {}"}
    assert resolve_state_turn_protocol(empty_turn)["instructions"] != ""


def test_state_history_points_preserve_and_project_protocol():
    from toas.runtime.state_step import extract_state_history_points, project_state_history_points

    turns = [
        {
            "role": "state",
            "content": "protocol: toas.state-step/1\nstate: {step: 1}",
            "marker": "## TOAS:STATE/1",
        },
        {
            "role": "state-diff",
            "content": "protocol:\n  ref: STATE/1\nstate_patch: {step: 2}",
            "marker": "## TOAS:STATE-DIFF [[1->2]]",
        },
        {
            "role": "state",
            "content": "protocol:\n  ref: STATE/1\nstate: {step: 2}",
            "marker": "## TOAS:STATE/2",
        },
    ]
    points = extract_state_history_points(turns)
    assert len(points) == 2
    assert points[0].protocol == "toas.state-step/1"
    assert points[1].protocol == {"ref": "STATE/1"}

    projected = project_state_history_points(points, snapshots="all", diffs="none")
    assert len(projected) == 2
    assert "protocol: toas.state-step/1" in projected[0]["content"]
    assert "ref: STATE/1" in projected[1]["content"]


def test_build_state_step_packet_hydrates_protocol_and_overlays(tmp_path):
    from toas.runtime.state_step import build_state_step_packet

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    session_text = (
        "## TOAS:STATE/1\n\nprotocol: toas.state-step/1\nstate: {step: 1}\n\n"
        "## TOAS:STATE/2\n\nprotocol:\n  ref: STATE/1\n  instructions: Special instructions\n  tools: [read_file]\nstate: {step: 2}\n"
    )

    packet = build_state_step_packet(
        events_path=events_path,
        state={"step": 2},
        observation="ready",
        session_text=session_text,
    )
    assert packet["instructions"] == "Special instructions"
    assert packet["tools"]["available"] == ["read_file"]
    assert set(packet["tools"]["definitions"].keys()) == {"read_file"}

    # Explicit instructions parameter overrides
    packet_override = build_state_step_packet(
        events_path=events_path,
        state={"step": 2},
        observation="ready",
        instructions="Overridden instructions",
        session_text=session_text,
    )
    assert packet_override["instructions"] == "Overridden instructions"
    assert packet_override["tools"]["available"] == ["read_file"]


def test_build_multi_state_sequence_packet_hydrates_protocol(tmp_path):
    from toas.runtime.state_step import build_multi_state_sequence_packet

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    turns = [
        {
            "role": "state",
            "content": "protocol: toas.state-step/1\nstate: {s: 1}",
            "marker": "## TOAS:STATE/1",
        },
        {"role": "user", "content": "advance"},
        {
            "role": "state",
            "content": "protocol:\n  ref: STATE/1\n  tools: [read_file]\n  schema:\n    outcome: [continue]\nstate: {s: 2}",
            "marker": "## TOAS:STATE/2",
        },
    ]

    packet = build_multi_state_sequence_packet(
        events_path=events_path,
        state={"s": 2},
        turns=turns,
        start_index=0,
    )
    assert packet["tools"]["available"] == ["read_file"]
    assert packet["schema"]["outcome"] == ["continue"]
    assert "Return one JSON object matching schema:" in packet["request_messages"][0]["content"]


def test_preview_and_step_state_thread_protocol(tmp_path):
    from toas.runtime.state_step import preview_state_request, step_state

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    custom_proto = {
        "instructions": "Echo protocol instruction",
        "schema": {"state_patch": "object", "tool_calls": "array"},
        "tools": {"available": ["read_file"], "definitions": {}, "protocol": "batch"},
    }

    # Preview
    preview = preview_state_request(
        events_path=events_path,
        state={"x": 1},
        observation="obs",
        protocol=custom_proto,
    )
    assert preview["phase"] == "infer"
    req_body = json.loads(preview["request_messages"][0]["content"])
    assert req_body["instructions"] == "Echo protocol instruction"
    assert req_body["tools"]["available"] == ["read_file"]

    # Step
    received_packet = {}

    def _generate(pkt):
        received_packet.update(pkt)
        return {"content": json.dumps({"state_patch": {"x": 2}, "tool_calls": []})}

    result = step_state(
        events_path=events_path,
        state={"x": 1},
        observation="obs",
        protocol=custom_proto,
        generate=_generate,
        execute_call=lambda _c: None,
    )
    assert result["phase"] == "infer"
    assert received_packet["instructions"] == "Echo protocol instruction"
    assert received_packet["tools"]["available"] == ["read_file"]


def test_protocol_coverage_edge_branches(tmp_path):
    from toas.runtime.state_step import (
        build_multi_state_sequence_packet,
        build_state_step_packet,
        extract_state_history_points,
        render_state_turn,
        resolve_state_turn_protocol,
    )

    # Line 348: render_state_turn with standalone instructions
    rendered = render_state_turn({"g": 1}, instructions="standalone instructions")
    assert "standalone instructions" in rendered

    # Lines 642, 644: state-diff updating existing handle with protocol & instructions
    turns = [
        {"role": "state", "content": "state: {step: 1}", "marker": "## TOAS:STATE [[alpha]]"},
        {
            "role": "state-diff",
            "content": "protocol: toas.state-step/1\ninstructions: updated\nstate_patch: {step: 2}",
            "marker": "## TOAS:STATE-DIFF [[alpha->alpha]]",
        },
    ]
    points = extract_state_history_points(turns)
    assert len(points) == 1
    assert points[0].protocol == "toas.state-step/1"
    assert points[0].instructions == "updated"

    # Line 1478: resolve_state_turn_protocol without ref and non-dict schema
    proto_no_ref_schema = resolve_state_turn_protocol({"schema": "scalar-schema"})
    assert proto_no_ref_schema["schema"] == "scalar-schema"

    # Line 1496: resolve_state_turn_protocol without ref and scalar tools
    proto_no_ref_tools = resolve_state_turn_protocol({"tools": "scalar-tools"})
    assert proto_no_ref_tools["tools"] == "scalar-tools"

    # Lines 1528-1530: build_state_step_packet with session_text state turn having legacy instructions
    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    session_text = "## TOAS:STATE/1\n\ninstructions: legacy only\nstate: {x: 1}\n"
    pkt = build_state_step_packet(
        events_path=events_path,
        state={"x": 1},
        observation="o",
        session_text=session_text,
    )
    assert pkt["instructions"] == "legacy only"

    # Malformed session_text triggers lines 1529-1530 (except Exception: pass)
    pkt_malformed = build_state_step_packet(
        events_path=events_path,
        state={"x": 1},
        observation="o",
        session_text="malformed session without state markers",
    )
    assert pkt_malformed["state"] == {"x": 1}

    # Lines 1610-1611: build_multi_state_sequence_packet with explicit instructions override
    seq_turns = [
        {"role": "state", "content": "state: {s: 1}", "marker": "## TOAS:STATE/1"},
    ]
    seq_pkt = build_multi_state_sequence_packet(
        events_path=events_path,
        state={"s": 1},
        turns=seq_turns,
        start_index=0,
        instructions="seq override",
    )
    assert seq_pkt["instructions"] == "seq override"


def test_preview_state_request_with_operator_authored_pending_tools_without_prior_transition(
    tmp_path,
):
    from toas.runtime.state_step import preview_state_request

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")
    preview = preview_state_request(
        events_path=events_path,
        state={"goal": "test"},
        observation="obs",
        pending_tool_calls=[{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}],
    )
    assert preview["phase"] == "execute_batch"
    assert preview["status"] == "pending"
    assert preview["transition_id"] is None


def test_is_stale_pending_with_malformed_session_text(tmp_path):
    from toas.runtime.state_step import _is_stale_pending

    pending = {"transition_id": "st1", "tool_calls": [{"tool_name": "shell"}]}
    records = [{"kind": "state_transition", "transition_id": "st1", "status": "pending"}]
    stale = _is_stale_pending(
        pending, records, session_text="not a state transcript", pending_tool_calls=None
    )
    assert stale is False


def test_state_step_with_report_and_terminal_outcome(tmp_path):
    from toas.graph import read_log
    from toas.runtime.state_step import preview_state_request, step_state

    events = tmp_path / "events.jsonl"
    result = step_state(
        events_path=events,
        state={"goal": "list tasks"},
        observation="here are tasks",
        generate=lambda _p: {
            "content": json.dumps(
                {
                    "state_patch": {"progress": ["done"]},
                    "tool_calls": [],
                    "outcome": "complete",
                    "report": "Found 46 open tasks in repository.",
                }
            )
        },
        execute_call=lambda _c: None,
    )
    assert result["phase"] == "infer"
    assert result["outcome"] == "complete"
    assert result["report"] == "Found 46 open tasks in repository."
    records = read_log(str(events))
    st = [r for r in records if r.get("kind") == "state_transition"][-1]
    assert st["outcome"] == "complete"
    assert st["report"] == "Found 46 open tasks in repository."

    # Next step on completed horizon is terminal
    next_result = step_state(
        events_path=events,
        state={"goal": "list tasks", "progress": ["done"]},
        observation="already done",
        generate=lambda _p: pytest.fail("should not infer"),
        execute_call=lambda _c: None,
    )
    assert next_result["phase"] == "terminal"
    assert next_result["status"] == "completed"
    assert next_result["report"] == "Found 46 open tasks in repository."

    # Preview on completed horizon returns terminal with report
    preview = preview_state_request(
        events_path=events,
        state={"goal": "list tasks", "progress": ["done"]},
        observation=None,
    )
    assert preview["phase"] == "terminal"
    assert preview["status"] == "completed"
    assert preview["report"] == "Found 46 open tasks in repository."


def test_state_step_invalid_report_type_raises(tmp_path):
    from toas.runtime.state_step import step_state

    events = tmp_path / "events.jsonl"
    with pytest.raises(ValueError, match="report must be a string"):
        step_state(
            events_path=events,
            state={"goal": "test"},
            observation=None,
            generate=lambda _p: {
                "content": json.dumps(
                    {
                        "state_patch": {},
                        "tool_calls": [],
                        "report": 12345,
                    }
                )
            },
            execute_call=lambda _c: None,
        )


def test_parse_and_render_state_turn_with_report_and_outcome():
    from toas.runtime.state_step import parse_state_turn, render_state_turn

    rendered = render_state_turn(
        {"goal": "completed task"},
        outcome="complete",
        report="Line 1 of report\nLine 2 of report",
        format="markdown",
    )
    assert "outcome: complete" in rendered
    assert "report: |-" in rendered
    assert "Line 1 of report" in rendered

    parsed = parse_state_turn(rendered)
    assert parsed["outcome"] == "complete"
    assert parsed["report"] == "Line 1 of report\nLine 2 of report"

    # Single-line report
    single_rendered = render_state_turn(
        {"goal": "completed task"},
        outcome="complete",
        report="Single line summary",
        format="yaml",
    )
    assert "report: Single line summary" in single_rendered
    single_parsed = parse_state_turn(single_rendered)
    assert single_parsed["report"] == "Single line summary"

    # Invalid outcome or report types in parse_state_turn
    with pytest.raises(ValueError, match="state turn outcome must be a string"):
        parse_state_turn("## TOAS:STATE/1\n\nstate:\n  goal: x\noutcome: 123\n")
    with pytest.raises(ValueError, match="state turn report must be a string"):
        parse_state_turn("## TOAS:STATE/1\n\nstate:\n  goal: x\nreport: [1, 2]\n")


def test_build_state_step_packet_expands_scratch_artifact_references(tmp_path):
    from toas.runtime.state_step import build_state_step_packet

    scratch_dir = tmp_path / ".toas" / "scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    block_id = "ib_spill12345678"
    scratch_file = scratch_dir / f"{block_id}.txt"
    lines = [f"task_item_{i}" for i in range(1, 10)]
    scratch_file.write_text("\n".join(lines), encoding="utf-8")

    events = tmp_path / ".toas" / "events.jsonl"
    events.touch()

    # 1. Explicit ref object in artifacts
    state1 = {
        "goal": "read spilled tasks",
        "artifacts": [{"ref": f".toas/scratch/{block_id}.txt"}],
    }
    packet1 = build_state_step_packet(
        events_path=events,
        state=state1,
        observation=None,
    )
    expanded_art1 = packet1["state"]["artifacts"][0]
    assert "task_item_1" in expanded_art1
    assert "task_item_9" in expanded_art1
    assert f"block_id={block_id}" in expanded_art1
    assert f"path=.toas/scratch/{block_id}.txt" in expanded_art1

    # 2. Sliced scratch path in artifacts
    state2 = {
        "goal": "read slice",
        "artifacts": [f".toas/scratch/{block_id}.txt:2-5"],
    }
    packet2 = build_state_step_packet(
        events_path=events,
        state=state2,
        observation=None,
    )
    expanded_art2 = packet2["state"]["artifacts"][0]
    assert "task_item_2" in expanded_art2
    assert "task_item_5" in expanded_art2
    assert "task_item_1" not in expanded_art2
    assert "task_item_6" not in expanded_art2

    # 3. Structured artifact dict with metadata and ref: only ref expands, id and path preserved
    state3 = {
        "goal": "structured artifact with ref",
        "artifacts": [
            {
                "id": block_id,
                "path": f".toas/scratch/{block_id}.txt",
                "description": "Full task listing",
                "ref": block_id,
            }
        ],
    }
    packet3 = build_state_step_packet(
        events_path=events,
        state=state3,
        observation=None,
    )
    art3 = packet3["state"]["artifacts"][0]
    assert art3["id"] == block_id
    assert art3["path"] == f".toas/scratch/{block_id}.txt"
    assert art3["description"] == "Full task listing"
    assert "task_item_1" in art3["ref"]

    # 4. Structured artifact dict without ref: metadata strings are never corrupted into file blocks
    state4 = {
        "goal": "structured artifact without ref",
        "artifacts": [
            {
                "id": block_id,
                "path": f".toas/scratch/{block_id}.txt",
                "description": "Full task listing",
            }
        ],
    }
    packet4 = build_state_step_packet(
        events_path=events,
        state=state4,
        observation=None,
    )
    art4 = packet4["state"]["artifacts"][0]
    assert art4["id"] == block_id
    assert art4["path"] == f".toas/scratch/{block_id}.txt"
    assert art4["description"] == "Full task listing"

    # 5. (ref: .toas/scratch/...) wrapper in artifacts
    state5 = {
        "goal": "read ref wrapped",
        "artifacts": [f"(ref: .toas/scratch/{block_id}.txt)"],
    }
    packet5 = build_state_step_packet(
        events_path=events,
        state=state5,
        observation=None,
    )
    expanded_art5 = packet5["state"]["artifacts"][0]
    assert "task_item_1" in expanded_art5


def test_build_multi_state_sequence_packet_expands_scratch_artifact_references(tmp_path):
    from toas.runtime.state_step import build_multi_state_sequence_packet

    scratch_dir = tmp_path / ".toas" / "scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    block_id = "ib_multi98765432"
    (scratch_dir / f"{block_id}.txt").write_text(
        "item_alpha\nitem_beta\nitem_gamma", encoding="utf-8"
    )

    events = tmp_path / ".toas" / "events.jsonl"
    events.touch()

    turns = [
        {"role": "state", "content": "state: {step: 1}", "marker": "## TOAS:STATE [[t1]]"},
        {"role": "user", "content": "Advance."},
    ]
    state = {
        "step": 1,
        "artifacts": [f"(ref: .toas/scratch/{block_id}.txt)"],
    }
    packet = build_multi_state_sequence_packet(
        events_path=events,
        state=state,
        turns=turns,
        start_index=0,
    )
    expanded = packet["state"]["artifacts"][0]
    assert "item_alpha" in expanded
    assert "item_gamma" in expanded
    assert f"block_id={block_id}" in expanded


def test_terminal_report_reference_expansion(tmp_path):
    from toas.runtime.state_step import (
        append_state_step_records,
        preview_state_request,
        step_state,
    )

    scratch_dir = tmp_path / ".toas" / "scratch"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    block_id = "ib_tasks_report_99"
    (scratch_dir / f"{block_id}.txt").write_text(
        "task_1.md\ntask_2.md\ntask_3.md\n", encoding="utf-8"
    )

    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.touch()

    report_with_ref = f"Summary of tasks:\n(ref: .toas/scratch/{block_id}.txt)"
    state = {"goal": "list tasks"}

    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_term_report",
                "status": "completed",
                "outcome": "complete",
                "state_before": state,
                "state_after": state,
                "report": report_with_ref,
            }
        ],
    )

    # 1. preview_state_request expands report references
    req = preview_state_request(
        events_path=events_path,
        state=state,
        observation=None,
    )
    assert req["phase"] == "terminal"
    assert "Summary of tasks:" in req["report"]
    assert f"block_id={block_id}" in req["report"]
    assert "task_1.md\ntask_2.md\ntask_3.md" in req["report"]

    # 2. step_state expands report references
    step_res = step_state(
        events_path=events_path,
        state=state,
        observation=None,
        generate=lambda _: {},
        execute_call=lambda _: {},
    )
    assert step_res["phase"] == "terminal"
    assert "Summary of tasks:" in step_res["report"]
    assert f"block_id={block_id}" in step_res["report"]
    assert "task_1.md\ntask_2.md\ntask_3.md" in step_res["report"]

    # 3. Whole-string fenced block reference in report
    fenced_report = f"```text block_id={block_id}\n(ref: {block_id})\n```"
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_term_fenced",
                "status": "completed",
                "outcome": "complete",
                "state_before": state,
                "state_after": state,
                "report": fenced_report,
            }
        ],
    )
    req_fenced = preview_state_request(
        events_path=events_path,
        state=state,
        observation=None,
    )
    assert "task_1.md" in req_fenced["report"]

    # 4. Report containing code fence and unresolved reference
    mixed_report = "Notes:\n```python\nprint(1)\n```\n(ref: ib_nonexistent)"
    append_state_step_records(
        str(events_path),
        [
            {
                "kind": "state_transition",
                "transition_id": "st_term_mixed",
                "status": "completed",
                "outcome": "complete",
                "state_before": state,
                "state_after": state,
                "report": mixed_report,
            }
        ],
    )
    req_mixed = preview_state_request(
        events_path=events_path,
        state=state,
        observation=None,
    )
    assert "```python\nprint(1)\n```" in req_mixed["report"]
    assert "(ref: ib_nonexistent)" in req_mixed["report"]


def test_parse_and_render_state_turn_continue_on_error():
    from toas.runtime.state_step import parse_state_turn, render_state_turn

    # Invalid non-bool continue_on_error
    with pytest.raises(ValueError, match="state turn continue_on_error must be a boolean"):
        parse_state_turn("## TOAS:STATE/1\n\nstate: {}\ncontinue_on_error: 'yes'")

    # Valid bool in render and parse roundtrip
    rendered = render_state_turn({"goal": "explore"}, continue_on_error=True)
    assert "continue_on_error: true" in rendered
    parsed = parse_state_turn(rendered)
    assert parsed["continue_on_error"] is True

    # Omitted when None
    rendered_none = render_state_turn({"goal": "explore"})
    assert "continue_on_error" not in rendered_none


def test_step_state_invalid_continue_on_error_in_model_response(tmp_path):
    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True, exist_ok=True)

    with pytest.raises(ValueError, match="state-step response continue_on_error must be a boolean"):
        step_state(
            events_path=events,
            state={},
            observation=None,
            generate=lambda _p: {
                "content": '{"state_patch": {}, "tool_calls": [], "continue_on_error": "not-bool"}'
            },
            execute_call=lambda _c: None,
        )

    records = read_log(str(events))
    assert any(
        r.get("kind") == "state_transition"
        and r.get("status") == "failed"
        and "continue_on_error must be a boolean" in str(r.get("error"))
        for r in records
    )


def test_step_state_model_batch_continue_on_error(tmp_path):
    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True, exist_ok=True)

    # Turn 1: model returns batch with continue_on_error=True
    infer_res = step_state(
        events_path=events,
        state={"goal": "survey"},
        observation=None,
        generate=lambda _p: {
            "content": json.dumps(
                {
                    "state_patch": {"step": 1},
                    "tool_calls": [
                        {"tool_name": "read_file", "args": {"path": "missing.txt"}},
                        {"tool_name": "echo", "args": {"text": "hello"}},
                    ],
                    "continue_on_error": True,
                }
            )
        },
        execute_call=lambda _c: None,
    )
    assert infer_res["phase"] == "infer"
    assert infer_res["continue_on_error"] is True
    assert len(infer_res["tool_calls"]) == 2

    # Turn 2: execute_batch executes both calls despite first failing
    def _execute(call):
        name = call.get("tool_name")
        if name == "read_file":
            raise ToolOutcomeError("failed", "file not found: missing.txt", tool_name="read_file")
        return [{"role": "result", "content": "hello"}]

    batch_res = step_state(
        events_path=events,
        state={"goal": "survey", "step": 1},
        observation=None,
        generate=lambda _p: None,
        execute_call=_execute,
    )
    assert batch_res["phase"] == "execute_batch"
    assert batch_res["status"] == "failed"
    assert len(batch_res["outcomes"]) == 2
    assert batch_res["outcomes"][0]["status"] == "failed"
    assert batch_res["outcomes"][0]["tool_name"] == "read_file"
    assert batch_res["outcomes"][1]["status"] == "completed"
    assert batch_res["outcomes"][1]["tool_name"] == "echo"

    # Turn 3: next preview packet includes outcomes from BOTH tools in compound observation
    from toas.runtime.state_step import build_state_step_packet

    packet = build_state_step_packet(
        events_path=events,
        state={"goal": "survey", "step": 1},
        observation=None,
    )
    obs = packet["observation"]
    assert len(obs["tool_outcomes"]) == 2
    assert obs["tool_outcomes"][0]["status"] == "failed"
    assert obs["tool_outcomes"][1]["status"] == "completed"


def test_step_state_operator_batch_continue_on_error(tmp_path):
    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True, exist_ok=True)

    calls = [
        {"tool_name": "tool_fail", "args": {}},
        {"tool_name": "tool_ok", "args": {}},
    ]

    def _execute(call):
        if call.get("tool_name") == "tool_fail":
            raise RuntimeError("fail")
        return [{"role": "result", "content": "ok"}]

    # With continue_on_error=True
    res = step_state(
        events_path=events,
        state={},
        observation=None,
        pending_tool_calls=calls,
        continue_on_error=True,
        generate=lambda _p: None,
        execute_call=_execute,
    )
    assert res["phase"] == "execute_batch"
    assert len(res["outcomes"]) == 2
    assert res["outcomes"][0]["status"] == "failed"
    assert res["outcomes"][1]["status"] == "completed"


def test_step_state_user_batch_continue_on_error(tmp_path):
    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True, exist_ok=True)

    calls = [
        {"tool_name": "tool_fail", "args": {}},
        {"tool_name": "tool_ok", "args": {}},
    ]

    def _execute_user(call):
        if call.get("tool_name") == "tool_fail":
            return [{"payload": {"ok": False, "summary": "fail", "tool_name": "tool_fail"}}]
        return [{"payload": {"ok": True, "result": "ok"}}]

    res = step_state(
        events_path=events,
        state={},
        observation="user action",
        user_turn_digest="digest_123",
        user_tool_calls=calls,
        continue_on_error=True,
        generate=lambda _p: None,
        execute_call=lambda _c: None,
        execute_user_call=_execute_user,
    )
    assert res["phase"] == "consolidate_user"
    assert len(res["outcomes"]) == 2
    assert res["outcomes"][0]["status"] == "failed"
    assert res["outcomes"][1]["status"] == "completed"


def test_parse_state_response_prose_resilience():
    # Whole fence with invalid JSON inside falls through to raw scan
    content_broken_fence = (
        '```json\n{invalid json}\n```\n{"state_patch": {"step": 1}, "tool_calls": []}'
    )
    res = _parse_state_response(content_broken_fence)
    assert res["state_patch"] == {"step": 1}

    # Leading prose before fenced JSON
    content_leading = (
        "I have analyzed the repository state.\n"
        "Here is the proposed update:\n"
        "```json\n"
        "{\n"
        '  "state_patch": {"progress": ["analyzed"]},\n'
        '  "tool_calls": []\n'
        "}\n"
        "```\n"
    )
    res = _parse_state_response(content_leading)
    assert res["state_patch"] == {"progress": ["analyzed"]}

    # Trailing prose after fenced JSON
    content_trailing = (
        "```json\n"
        "{\n"
        '  "state_patch": {"step": 2},\n'
        '  "tool_calls": []\n'
        "}\n"
        "```\n"
        "Please proceed with executing the plan.\n"
    )
    res = _parse_state_response(content_trailing)
    assert res["state_patch"] == {"step": 2}

    # Both leading and trailing prose
    content_both = (
        "Thinking about the problem...\n"
        "```json\n"
        '{"state_patch": {"step": 3}, "tool_calls": []}\n'
        "```\n"
        "Done thinking."
    )
    res = _parse_state_response(content_both)
    assert res["state_patch"] == {"step": 3}

    # Non-JSON code fences in prose followed by JSON proposal
    content_mixed_fences = (
        "Here is some shell code:\n"
        "```bash\n"
        "toas step\n"
        "```\n"
        "And here is the JSON proposal:\n"
        "```json\n"
        '{"state_patch": {"step": 4}, "tool_calls": []}\n'
        "```\n"
    )
    res = _parse_state_response(content_mixed_fences)
    assert res["state_patch"] == {"step": 4}

    # Bare JSON inside prose (no code fences)
    content_bare = (
        'I suggest we patch the state:\n{"state_patch": {"step": 5}, "tool_calls": []}\nThank you.'
    )
    res = _parse_state_response(content_bare)
    assert res["state_patch"] == {"step": 5}

    # Bare JSON with non-proposal JSON snippet in prose
    content_snippet = (
        'Example config is {"max_tokens": 100}.\n'
        'Actual proposal:\n{"state_patch": {"step": 6}, "tool_calls": []}\n'
    )
    res = _parse_state_response(content_snippet)
    assert res["state_patch"] == {"step": 6}

    # XML tag followed by valid JSON proposal
    content_xml_prefix = '<tool_call>\n{"state_patch": {"step": 7}, "tool_calls": []}'
    res = _parse_state_response(content_xml_prefix)
    assert res["state_patch"] == {"step": 7}


def test_parse_state_response_rejects_ambiguity_and_missing_fields(tmp_path):
    events = tmp_path / "events.jsonl"

    # Ambiguous fenced proposals
    content_fenced_ambiguous = (
        "```json\n"
        '{"state_patch": {"step": 1}, "tool_calls": []}\n'
        "```\n"
        "```json\n"
        '{"state_patch": {"step": 2}, "tool_calls": []}\n'
        "```\n"
    )
    with pytest.raises(ValueError, match="multiple candidate state-step JSON proposals"):
        _parse_state_response(content_fenced_ambiguous)

    # Ambiguous bare proposals
    content_bare_ambiguous = (
        '{"state_patch": {"step": 1}, "tool_calls": []}\n'
        '{"state_patch": {"step": 2}, "tool_calls": []}\n'
    )
    with pytest.raises(ValueError, match="multiple candidate state-step JSON proposals"):
        _parse_state_response(content_bare_ambiguous)

    # Ambiguous fenced and bare proposals
    content_mixed_ambiguous = (
        '{"state_patch": {"step": 1}, "tool_calls": []}\n'
        "```json\n"
        '{"state_patch": {"step": 2}, "tool_calls": []}\n'
        "```\n"
    )
    with pytest.raises(ValueError, match="multiple candidate state-step JSON proposals"):
        _parse_state_response(content_mixed_ambiguous)

    # Unrecognized XML-only failure without JSON proposal or valid <tool_call>
    content_xml_only = "<thought>just thinking</thought>"
    with pytest.raises(
        json.JSONDecodeError, match="no valid state-step JSON proposal"
    ) as xml_exc_info:
        _parse_state_response(content_xml_only)
    assert "line 1 column 1" not in str(xml_exc_info.value)

    # Fenced JSON syntax error must surface inner JSONDecodeError, snippet, and line/col
    bad_fenced = (
        "Prose before fence.\n"
        "```json\n"
        '{\n  "state_patch": {"step": 4b},\n  "tool_calls": []\n}\n'
        "```\n"
    )
    with pytest.raises(json.JSONDecodeError, match="Expecting ',' delimiter") as bad_exc_info:
        _parse_state_response(bad_fenced)
    assert '"step": 4b' in str(bad_exc_info.value)
    assert "line 4 column" in str(bad_exc_info.value)
    assert isinstance(bad_exc_info.value.__cause__, json.JSONDecodeError)

    # Long offending line is bounded around the error position
    long_bad = '{\n  "state_patch": {"note": "' + ("x" * 200) + '", "step": 4b}\n}'
    with pytest.raises(json.JSONDecodeError, match="Expecting ',' delimiter") as long_exc_info:
        _parse_state_response(long_bad)
    assert '"step": 4b' in str(long_exc_info.value)

    # Missing state_patch in step_state must be rejected
    with pytest.raises(
        ValueError, match="requires an object state_patch and an array of tool_calls"
    ):
        step_state(
            events_path=events,
            state={},
            observation=None,
            generate=lambda _p: {"content": '{"tool_calls": []}'},
            execute_call=lambda _c: None,
        )

    # Missing tool_calls in step_state must be rejected
    with pytest.raises(
        ValueError, match="requires an object state_patch and an array of tool_calls"
    ):
        step_state(
            events_path=events,
            state={},
            observation=None,
            generate=lambda _p: {"content": '{"state_patch": {}}'},
            execute_call=lambda _c: None,
        )

    # Explicit empty patch is accepted
    res = step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda _p: {"content": '{"state_patch": {}, "tool_calls": []}'},
        execute_call=lambda _c: None,
    )
    assert res["status"] == "completed"


def test_step_state_rejection_recovery_feedback_and_outcome_preservation(tmp_path):
    events = tmp_path / "events.jsonl"
    executed_tools = []

    def mock_executor(call):
        executed_tools.append(call)
        return [{"result": "ok", "call": call}]

    # Turn 1: model proposes tool call
    res1 = step_state(
        events_path=events,
        state={"goal": "test"},
        observation=None,
        generate=lambda _p: {
            "content": json.dumps(
                {
                    "state_patch": {"progress": ["tool requested"]},
                    "tool_calls": [{"tool_name": "read_file", "args": {"path": "a.txt"}}],
                }
            )
        },
        execute_call=mock_executor,
    )
    assert res1["status"] == "pending"
    assert res1["phase"] == "infer"

    # Turn 2: execute pending tools
    res2 = step_state(
        events_path=events,
        state=res1["state"],
        observation=None,
        generate=lambda _p: None,
        execute_call=mock_executor,
    )
    assert res2["status"] == "completed"
    assert res2["phase"] == "execute_batch"
    assert len(executed_tools) == 1

    # Turn 3: model emits invalid XML response (missing JSON state proposal)
    with pytest.raises(ValueError, match="invalid state-step JSON response"):
        step_state(
            events_path=events,
            state=res1["state"],
            observation=None,
            generate=lambda _p: {"content": "I am thinking...\n<thought>read_file</thought>"},
            execute_call=mock_executor,
        )

    log = read_log(str(events))
    assert log[-1]["status"] == "failed"
    assert log[-1]["failure_phase"] == "response_validation"

    # Turn 4: Recovery step
    packet_captured = []

    def recovery_gen(packet):
        packet_captured.append(packet)
        return {
            "content": (
                "Understood the error. Here is the valid proposal:\n"
                "```json\n"
                '{"state_patch": {"progress": ["tool requested", "recovered"]}, "tool_calls": []}\n'
                "```\n"
            )
        }

    res4 = step_state(
        events_path=events,
        state=res1["state"],
        observation=None,
        generate=recovery_gen,
        execute_call=mock_executor,
    )
    assert res4["status"] == "completed"
    assert res4["state"]["progress"] == ["tool requested", "recovered"]

    # Verify recovery packet had format_rejection and preserved tool outcomes
    packet = packet_captured[0]
    obs = packet["observation"]
    assert "format_rejection" in obs
    assert "invalid state-step JSON response" in obs["format_rejection"]["error"]
    assert len(obs["tool_outcomes"]) == 1
    assert obs["tool_outcomes"][0]["result"][0]["result"] == "ok"

    # Turn 5: Subsequent step should not carry format_rejection
    next_packet_captured = []
    res5 = step_state(
        events_path=events,
        state=res4["state"],
        observation="new task",
        generate=lambda p: (
            next_packet_captured.append(p) or {"content": '{"state_patch": {}, "tool_calls": []}'}
        ),
        execute_call=mock_executor,
    )
    assert res5["status"] == "completed"
    assert "format_rejection" not in next_packet_captured[0]["observation"]


def test_step_state_rejection_recovery_with_user_origin_state_observation(tmp_path):
    events = tmp_path / "events.jsonl"
    t_id = "st_user_obs"

    # Write a user-origin transition with state_observation
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "source": "user",
                "status": "completed",
            },
            {
                "kind": "state_observation",
                "transition_id": t_id,
                "observation": {"operator_observation": "user input", "tool_outcomes": []},
            },
            {
                "kind": "state_transition",
                "transition_id": "st_failed_response",
                "status": "failed",
                "failure_phase": "response_validation",
                "error": "syntax error",
                "response_content": "broken",
            },
        ],
    )

    packet_seen = []
    step_state(
        events_path=events,
        state={},
        observation=None,
        generate=lambda p: (
            packet_seen.append(p) or {"content": '{"state_patch": {}, "tool_calls": []}'}
        ),
        execute_call=lambda _c: None,
    )
    assert len(packet_seen) == 1
    obs = packet_seen[0]["observation"]
    assert obs["operator_observation"] == "user input"
    assert "format_rejection" in obs
    assert obs["format_rejection"]["error"] == "syntax error"


def test_extract_tool_result_content_variants():
    from toas.runtime.state_step import _extract_tool_result_content

    # 1. string directly
    assert _extract_tool_result_content("hello string") == "hello string"

    # 2. dict variants
    assert _extract_tool_result_content({"content": "content text"}) == "content text"
    assert _extract_tool_result_content({"stdout": "stdout text"}) == "stdout text"
    assert _extract_tool_result_content({"output": "output text"}) == "output text"
    assert _extract_tool_result_content({"summary": "summary text"}) == "summary text"
    assert (
        _extract_tool_result_content({"payload": {"content": "payload nested"}}) == "payload nested"
    )
    assert _extract_tool_result_content({"text": "text field"}) == "text field"

    # 3. list of result nodes
    nodes = [
        {"role": "result", "content": "line 1"},
        {"role": "result", "content": {"text": "line 2"}},
        {"role": "other", "data": "line 3"},
    ]
    extracted = _extract_tool_result_content(nodes)
    assert "line 1" in extracted
    assert "line 2" in extracted
    assert "line 3" in extracted

    # 4. empty list or non-dict items
    assert _extract_tool_result_content([]) == ""
    assert _extract_tool_result_content(12345) == "12345"


def test_resolve_reference_target_wrapped_ref():
    from toas.runtime.state_step import _resolve_reference_target

    res = _resolve_reference_target("(ref: ib_test)", blocks_by_id={"ib_test": "resolved_content"})
    assert res == "resolved_content"


def test_write_scratch_artifact(tmp_path, monkeypatch):
    from pathlib import Path

    from toas.runtime.state_step import _write_scratch_artifact

    # with explicit workspace_root
    ws = tmp_path / "workspace"
    ws.mkdir()
    rel_path = _write_scratch_artifact(ws, "ib_test123", "sample content")
    assert rel_path == ".toas/scratch/ib_test123.txt"
    assert (ws / ".toas" / "scratch" / "ib_test123.txt").read_text() == "sample content"

    # with workspace_root=None (writes relative to cwd)
    monkeypatch.chdir(ws)
    rel_path2 = _write_scratch_artifact(None, "ib_test456", "content 2")
    assert rel_path2 == ".toas/scratch/ib_test456.txt"
    assert (ws / ".toas" / "scratch" / "ib_test456.txt").read_text() == "content 2"

    # with OSError during write
    def raise_oserror(*args, **kwargs):
        raise OSError("mocked write error")

    monkeypatch.setattr(Path, "mkdir", raise_oserror)
    assert _write_scratch_artifact(ws, "ib_oserr", "content") == ".toas/scratch/ib_oserr.txt"


def test_inject_artifact_into_state():
    from toas.runtime.state_step import inject_artifact_into_state

    desc1 = {"id": "ib_1", "label": "l1", "ref": ".toas/scratch/ib_1.txt"}
    desc2 = {"id": "ib_2", "label": "l2", "ref": ".toas/scratch/ib_2.txt"}

    # 1. default target None -> artifacts list
    s1 = inject_artifact_into_state({}, "l1", None, desc1)
    assert s1 == {"artifacts": [desc1]}

    # 2. default target empty string -> artifacts list
    s1_empty = inject_artifact_into_state({}, "l1", "   ", desc1)
    assert s1_empty == {"artifacts": [desc1]}

    # 3. append to existing list
    s2 = inject_artifact_into_state(s1, "l2", "artifacts", desc2)
    assert s2 == {"artifacts": [desc1, desc2]}

    # 4. target is dict -> insert label as key
    s3 = inject_artifact_into_state({"notes": {}}, "l1", "notes", desc1)
    assert s3 == {"notes": {"l1": desc1}}

    # 5. target is primitive at artifacts -> replace with list
    s4 = inject_artifact_into_state({"artifacts": "invalid"}, "l1", "artifacts", desc1)
    assert s4 == {"artifacts": [desc1]}

    # 6. target is primitive at non-artifacts -> replace with dict
    s5 = inject_artifact_into_state({"notes": "invalid"}, "l1", "notes", desc1)
    assert s5 == {"notes": {"l1": desc1}}

    # 7. dotted path -> create intermediate dicts
    s6 = inject_artifact_into_state({}, "l1", "notes.evidence", desc1)
    assert s6 == {"notes": {"evidence": {"l1": desc1}}}

    # 8. dotted path with artifacts list -> create intermediate dicts, list at end
    s7 = inject_artifact_into_state({}, "l1", "deep.section.artifacts", desc1)
    assert s7 == {"deep": {"section": {"artifacts": [desc1]}}}

    # 9. dotted path where intermediate is non-dict -> overwritten with dict
    s8 = inject_artifact_into_state({"deep": "string"}, "l1", "deep.section.artifacts", desc1)
    assert s8 == {"deep": {"section": {"artifacts": [desc1]}}}


def test_ensure_artifact_in_state():
    from toas.runtime.state_step import _ensure_artifact_in_state

    desc1 = {"id": "ib_1", "label": "l1", "ref": ".toas/scratch/ib_1.txt"}
    desc2 = {"id": "ib_2", "label": "l1", "ref": ".toas/scratch/ib_2.txt"}
    desc3 = {"id": "ib_3", "label": "l3", "ref": ".toas/scratch/ib_3.txt"}

    # List target deduplication by id or label
    state_list = {"artifacts": [desc1]}
    assert _ensure_artifact_in_state(state_list, "l1", "artifacts", desc2) == state_list
    assert _ensure_artifact_in_state(state_list, "l2", "artifacts", desc1) == state_list

    # Dict target deduplication by label
    state_dict = {"notes": {"l1": desc1}}
    assert _ensure_artifact_in_state(state_dict, "l1", "notes", desc2) == state_dict

    # New insertion when not matching
    s_new = _ensure_artifact_in_state(state_list, "l3", "artifacts", desc3)
    assert len(s_new["artifacts"]) == 2


def test_apply_captured_artifacts_from_records():
    from toas.runtime.state_step import _apply_captured_artifacts_from_records

    # 1. records without state_tool_result or captured_artifact
    records = [
        {"kind": "state_transition", "status": "completed"},
        {"kind": "state_tool_result", "tool_name": "read_file", "status": "completed"},
        {"kind": "state_tool_result", "captured_artifact": "not-a-dict"},
        {"kind": "state_tool_result", "captured_artifact": {"label": ""}},
        {
            "kind": "state_tool_result",
            "captured_artifact": {"label": "l1", "descriptor": "not-a-dict"},
        },
    ]
    state = {"goal": "test"}
    assert _apply_captured_artifacts_from_records(records, state) == state

    # 2. records with valid captured_artifact
    desc = {"id": "ib_valid", "label": "listing", "ref": ".toas/scratch/ib_valid.txt"}
    records_with_capture = [
        *records,
        {
            "kind": "state_tool_result",
            "captured_artifact": {
                "label": "listing",
                "target": "artifacts",
                "descriptor": desc,
            },
        },
    ]
    synced = _apply_captured_artifacts_from_records(records_with_capture, state)
    assert synced["artifacts"] == [desc]


def test_direct_tool_artifact_capture_execute_batch_and_expansion(tmp_path):
    from toas.graph import read_log
    from toas.runtime.state_step import (
        append_state_step_records,
        build_state_step_packet,
        step_state,
    )

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)
    t_id = "st_direct_capture_1"

    # Seed an infer turn with pending tool call specifying label (default target "artifacts")
    pending_tool = {
        "tool_name": "read_file",
        "args": {"path": "tasks.txt"},
        "label": "open_tasks_listing",
    }
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "status": "pending",
                "source": "model",
                "state_before": {"goal": "list tasks"},
                "state_after": {"goal": "list tasks", "artifacts": []},
                "tool_calls": [pending_tool],
            },
            {
                "kind": "state_snapshot",
                "transition_id": t_id,
                "state": {"goal": "list tasks", "artifacts": []},
            },
        ],
    )

    executed_calls = []

    def fake_execute(call):
        executed_calls.append(call)
        return [{"role": "result", "content": "- task alpha\n- task beta\n- task gamma"}]

    # Turn N: execute_batch runs and captures artifact
    batch_res = step_state(
        events_path=events,
        state={"goal": "list tasks", "artifacts": []},
        observation=None,
        generate=lambda _: None,
        execute_call=fake_execute,
    )

    assert batch_res["phase"] == "execute_batch"
    assert batch_res["status"] == "completed"
    assert len(batch_res["outcomes"]) == 1
    assert "captured_artifact" in batch_res["outcomes"][0]
    captured = batch_res["outcomes"][0]["captured_artifact"]
    assert captured["label"] == "open_tasks_listing"
    assert captured["target"] == "artifacts"

    # Verify state in result has the artifact descriptor
    artifacts = batch_res["state"]["artifacts"]
    assert len(artifacts) == 1
    art = artifacts[0]
    assert art["label"] == "open_tasks_listing"
    assert art["id"].startswith("ib_")
    assert art["path"] == f".toas/scratch/{art['id']}.txt"
    assert art["ref"] == f".toas/scratch/{art['id']}.txt"

    # Verify scratch file exists with content
    scratch_file = tmp_path / ".toas" / "scratch" / f"{art['id']}.txt"
    assert scratch_file.is_file()
    assert "- task alpha" in scratch_file.read_text(encoding="utf-8")

    # Verify log records: state_diff and state_snapshot appended
    records = read_log(str(events))
    snapshots = [r for r in records if r.get("kind") == "state_snapshot"]
    assert len(snapshots) >= 2
    assert snapshots[-1]["state"]["artifacts"][0]["label"] == "open_tasks_listing"

    tool_results = [r for r in records if r.get("kind") == "state_tool_result"]
    assert len(tool_results) == 1
    assert "captured_artifact" in tool_results[0]

    # Turn N+1: build_state_step_packet has the artifact's ref expanded!
    packet = build_state_step_packet(
        events_path=events,
        state=batch_res["state"],
        observation=None,
    )
    expanded_art = packet["state"]["artifacts"][0]
    assert expanded_art["id"] == art["id"]
    assert expanded_art["label"] == "open_tasks_listing"
    assert expanded_art["path"] == art["path"]
    assert "- task alpha" in expanded_art["ref"]
    assert "- task beta" in expanded_art["ref"]


def test_direct_tool_artifact_capture_dotted_target(tmp_path):
    from toas.runtime.state_step import (
        append_state_step_records,
        build_state_step_packet,
        step_state,
    )

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)
    t_id = "st_direct_capture_dotted"

    pending_tool = {
        "tool_name": "shell",
        "args": {"argv": ["git", "diff", "--stat"]},
        "label": "diff_stat",
        "target": "notes.evidence",
    }
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "status": "pending",
                "source": "model",
                "state_before": {"goal": "review diff"},
                "state_after": {"goal": "review diff"},
                "tool_calls": [pending_tool],
            },
            {
                "kind": "state_snapshot",
                "transition_id": t_id,
                "state": {"goal": "review diff"},
            },
        ],
    )

    batch_res = step_state(
        events_path=events,
        state={"goal": "review diff"},
        observation=None,
        generate=lambda _: None,
        execute_call=lambda _: {"stdout": "2 files changed, 10 insertions"},
    )

    assert batch_res["phase"] == "execute_batch"
    target_dict = batch_res["state"]["notes"]["evidence"]
    assert "diff_stat" in target_dict
    art = target_dict["diff_stat"]
    assert art["label"] == "diff_stat"
    assert art["id"].startswith("ib_")

    # Turn N+1 expansion
    packet = build_state_step_packet(
        events_path=events,
        state=batch_res["state"],
        observation=None,
    )
    expanded_ref = packet["state"]["notes"]["evidence"]["diff_stat"]["ref"]
    assert "2 files changed" in expanded_ref


def test_tool_execution_without_label_leaves_state_untouched(tmp_path):
    from toas.graph import read_log
    from toas.runtime.state_step import append_state_step_records, step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)
    t_id = "st_normal_tool"

    pending_tool = {
        "tool_name": "shell",
        "args": {"argv": ["pwd"]},
    }
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "status": "pending",
                "source": "model",
                "state_before": {"goal": "normal"},
                "state_after": {"goal": "normal"},
                "tool_calls": [pending_tool],
            },
            {
                "kind": "state_snapshot",
                "transition_id": t_id,
                "state": {"goal": "normal"},
            },
        ],
    )

    batch_res = step_state(
        events_path=events,
        state={"goal": "normal"},
        observation=None,
        generate=lambda _: None,
        execute_call=lambda _: "/current/dir",
    )

    assert batch_res["phase"] == "execute_batch"
    assert batch_res["state"] == {"goal": "normal"}
    assert "captured_artifact" not in batch_res["outcomes"][0]

    # Verify no new snapshot appended for unchanged state
    records = read_log(str(events))
    snapshots = [r for r in records if r.get("kind") == "state_snapshot"]
    assert len(snapshots) == 1


def test_tool_failure_with_label_does_not_modify_state(tmp_path):
    from toas.runtime.state_step import ToolOutcomeError, append_state_step_records, step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)
    t_id = "st_failed_tool"

    pending_tool = {
        "tool_name": "shell",
        "args": {"argv": ["fail"]},
        "label": "failing_capture",
    }
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "status": "pending",
                "source": "model",
                "state_before": {"goal": "fail test"},
                "state_after": {"goal": "fail test"},
                "tool_calls": [pending_tool],
            },
            {
                "kind": "state_snapshot",
                "transition_id": t_id,
                "state": {"goal": "fail test"},
            },
        ],
    )

    def failing_execute(_):
        raise ToolOutcomeError("failed execution", status="failed")

    batch_res = step_state(
        events_path=events,
        state={"goal": "fail test"},
        observation=None,
        generate=lambda _: None,
        execute_call=failing_execute,
    )

    assert batch_res["phase"] == "execute_batch"
    assert batch_res["status"] == "failed"
    assert batch_res["state"] == {"goal": "fail test"}
    assert "captured_artifact" not in batch_res["outcomes"][0]


def test_user_authored_tool_direct_artifact_capture(tmp_path):
    from toas.runtime.state_step import step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)

    user_calls = [
        {
            "tool_name": "shell",
            "args": {"argv": ["git", "status"]},
            "label": "user_git_status",
        }
    ]

    res = step_state(
        events_path=events,
        state={"goal": "user run"},
        observation="run status",
        user_turn_digest="digest_user_tool",
        user_tool_calls=user_calls,
        execute_call=lambda _: None,
        execute_user_call=lambda _: {"stdout": "On branch main\nnothing to commit"},
        generate=lambda _: None,
    )

    assert res["phase"] == "consolidate_user"
    assert "artifacts" in res["state"]
    assert len(res["state"]["artifacts"]) == 1
    art = res["state"]["artifacts"][0]
    assert art["label"] == "user_git_status"
    assert art["id"].startswith("ib_")

    # Calling again with same user_turn_digest returns cached state with captured artifact
    res_repeat = step_state(
        events_path=events,
        state={"goal": "user run"},
        observation="run status",
        user_turn_digest="digest_user_tool",
        user_tool_calls=user_calls,
        execute_call=lambda _: None,
        execute_user_call=lambda _: None,
        generate=lambda _: None,
    )
    assert res_repeat["state"]["artifacts"][0]["label"] == "user_git_status"


def test_user_authored_tool_failure_does_not_capture_artifact(tmp_path):
    from toas.runtime.state_step import step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)

    user_calls = [
        {
            "tool_name": "shell",
            "args": {"argv": ["bad_cmd"]},
            "label": "failing_user_op",
        }
    ]

    res = step_state(
        events_path=events,
        state={"goal": "user fail"},
        observation="run fail",
        user_turn_digest="digest_user_fail",
        user_tool_calls=user_calls,
        execute_call=lambda _: None,
        execute_user_call=lambda _: [
            {"payload": {"ok": False, "summary": "not found", "outcome": "failed"}}
        ],
        generate=lambda _: None,
    )

    assert res["phase"] == "consolidate_user"
    assert res["status"] == "failed"
    assert "artifacts" not in res["state"]


def test_fence_io_channels_execute_batch_and_turn_recovery(tmp_path):
    from toas.graph import read_log
    from toas.runtime.state_step import (
        _apply_captured_artifacts_from_records,
        append_state_step_records,
        step_state,
    )

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)
    t_id = "st_fence_io_1"

    # Input file for stdin resolution
    (tmp_path / "hello.txt").write_text("sample input", encoding="utf-8")

    pending_tool = {
        "tool_name": "shell_script",
        "args": {"script": "cat"},
        "stdin": "hello.txt",
        "out": "artifacts/build.log",
        "err": "artifacts.build_err",
    }
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "status": "pending",
                "source": "model",
                "state_before": {"goal": "test fence io"},
                "state_after": {"goal": "test fence io", "artifacts": []},
                "tool_calls": [pending_tool],
            },
            {
                "kind": "state_snapshot",
                "transition_id": t_id,
                "state": {"goal": "test fence io", "artifacts": []},
            },
        ],
    )

    def fake_execute(call):
        assert call.get("args", {}).get("input") == "sample input"
        return {
            "stdout": "build success output",
            "stderr": "build warning output",
            "status": "completed",
        }

    batch_res = step_state(
        events_path=events,
        state={"goal": "test fence io", "artifacts": []},
        observation=None,
        generate=lambda _: None,
        execute_call=fake_execute,
    )

    assert batch_res["phase"] == "execute_batch"
    assert batch_res["status"] == "completed"
    assert len(batch_res["outcomes"]) == 1
    outcome = batch_res["outcomes"][0]
    assert "captured_artifacts" in outcome
    assert len(outcome["captured_artifacts"]) == 2
    assert outcome["captured_artifacts"][0]["label"] == "build.log"
    assert outcome["captured_artifacts"][1]["label"] == "build_err"

    # Check files written
    assert (tmp_path / "artifacts" / "build.log").read_text(
        encoding="utf-8"
    ) == "build success output"
    assert (tmp_path / "artifacts.build_err").read_text(encoding="utf-8") == "build warning output"

    # Check state artifacts
    artifacts = batch_res["state"]["artifacts"]
    assert len(artifacts) == 2
    labels = {a["label"] for a in artifacts}
    assert labels == {"build.log", "build_err"}

    # Turn N+1 recovery test via _apply_captured_artifacts_from_records
    records = read_log(str(events))
    synced_state = _apply_captured_artifacts_from_records(records, {"goal": "test fence io"})
    assert "artifacts" in synced_state
    synced_labels = {a["label"] for a in synced_state["artifacts"]}
    assert synced_labels == {"build.log", "build_err"}


def test_fence_io_channels_scratch_and_append_user_consolidation(tmp_path):
    from toas.runtime.state_step import step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)

    # First turn: write with out="scratch", err="scratch"
    user_calls_1 = [
        {
            "tool_name": "shell_script",
            "args": {"script": "echo scratch test"},
            "out": "scratch",
            "err": "scratch",
        }
    ]

    res_1 = step_state(
        events_path=events,
        state={"goal": "scratch redirection"},
        observation="run scratch",
        user_turn_digest="digest_scratch_1",
        user_tool_calls=user_calls_1,
        execute_call=lambda _: None,
        execute_user_call=lambda _: [
            {
                "stdout": "scratch out content",
                "stderr": "scratch err content",
                "status": "completed",
            }
        ],
        generate=lambda _: None,
    )

    assert res_1["phase"] == "consolidate_user"
    assert res_1["status"] == "completed"
    artifacts_1 = res_1["state"]["artifacts"]
    assert len(artifacts_1) == 2
    out_art = next(a for a in artifacts_1 if a["label"] == "stdout")
    err_art = next(a for a in artifacts_1 if a["label"] == "stderr")
    assert (tmp_path / out_art["path"]).read_text(encoding="utf-8") == "scratch out content"
    assert (tmp_path / err_art["path"]).read_text(encoding="utf-8") == "scratch err content"

    # Second turn: append to standard relative files
    user_calls_2 = [
        {
            "tool_name": "shell_script",
            "args": {
                "script": "echo step2",
                "out": "run.log",
                "err": "run.err",
                "append_out": True,
                "append_err": True,
            },
        }
    ]

    (tmp_path / "run.log").write_text("line1\n", encoding="utf-8")
    (tmp_path / "run.err").write_text("err1\n", encoding="utf-8")

    res_2 = step_state(
        events_path=events,
        state=res_1["state"],
        observation="run step2",
        user_turn_digest="digest_step2",
        user_tool_calls=user_calls_2,
        execute_call=lambda _: None,
        execute_user_call=lambda _: [
            {
                "stdout": "line2\n",
                "stderr": "err2\n",
                "status": "completed",
            }
        ],
        generate=lambda _: None,
    )

    assert res_2["phase"] == "consolidate_user"
    assert res_2["status"] == "completed"
    assert (tmp_path / "run.log").read_text(encoding="utf-8") == "line1\nline2\n"
    assert (tmp_path / "run.err").read_text(encoding="utf-8") == "err1\nerr2\n"

    # Also test non-dict result in _capture_fence_io_artifacts
    user_calls_3 = [
        {
            "tool_name": "shell_script",
            "args": {"script": "echo step3"},
            "out": "raw.txt",
        }
    ]
    res_3 = step_state(
        events_path=events,
        state=res_2["state"],
        observation="run step3",
        user_turn_digest="digest_step3",
        user_tool_calls=user_calls_3,
        execute_call=lambda _: None,
        execute_user_call=lambda _: "plain string output",
        generate=lambda _: None,
    )
    assert res_3["status"] == "completed"
    assert (tmp_path / "raw.txt").read_text(encoding="utf-8") == "plain string output"


def test_capture_fence_io_artifacts_coverage_branches(tmp_path):
    from toas.runtime.state_step import (
        _capture_fence_io_artifacts,
        _extract_tool_result_stderr,
    )

    # Test _extract_tool_result_stderr branches
    assert _extract_tool_result_stderr({"stderr": "err msg"}) == "err msg"
    assert _extract_tool_result_stderr({"payload": {"stderr": "nested err"}}) == "nested err"
    assert (
        _extract_tool_result_stderr([{"stderr": "err1"}, {"payload": {"stderr": "err2"}}])
        == "err1\nerr2"
    )
    assert _extract_tool_result_stderr(123) == ""

    # Test non-applied scratch and dot notation for out & err
    call = {
        "out": "artifacts.dot_out",
        "err": "artifacts/slash_err",
    }
    state = {"artifacts": []}
    new_state, mod, captured = _capture_fence_io_artifacts(
        call=call,
        result="primitive non dict result",
        state=state,
        workspace_root=tmp_path,
    )
    assert mod is True
    assert len(captured) == 2
    assert captured[0]["label"] == "dot_out"
    assert captured[1]["label"] == "slash_err"

    # Test non-applied scratch destination for both out and err
    call_scratch = {
        "out": "scratch",
        "err": "scratch",
    }
    new_state2, mod2, captured2 = _capture_fence_io_artifacts(
        call=call_scratch,
        result="primitive scratch result",
        state=state,
        workspace_root=tmp_path,
    )
    assert mod2 is True
    assert len(captured2) == 2
    assert captured2[0]["label"] == "stdout"
    assert captured2[1]["label"] == "stderr"
    assert (tmp_path / captured2[0]["descriptor"]["path"]).is_file()
    assert (tmp_path / captured2[1]["descriptor"]["path"]).is_file()

    # Test dot notation for err
    call_err_dot = {
        "err": "artifacts.err_dot",
    }
    new_state3, mod3, captured3 = _capture_fence_io_artifacts(
        call=call_err_dot,
        result="primitive err dot",
        state=state,
        workspace_root=tmp_path,
    )
    assert mod3 is True
    assert captured3[0]["label"] == "err_dot"


def test_execute_batch_unresolvable_stdin_fails_closed(tmp_path):
    from toas.runtime.state_step import append_state_step_records, step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)
    t_id = "st_unresolvable_batch"

    pending_tool = {
        "tool_name": "shell_script",
        "args": {"script": "cat"},
        "stdin": "nonexistent_file_for_stdin.txt",
    }
    append_state_step_records(
        str(events),
        [
            {
                "kind": "state_transition",
                "transition_id": t_id,
                "status": "pending",
                "source": "model",
                "state_before": {"goal": "test fail closed"},
                "state_after": {"goal": "test fail closed", "artifacts": []},
                "tool_calls": [pending_tool],
            },
            {
                "kind": "state_snapshot",
                "transition_id": t_id,
                "state": {"goal": "test fail closed", "artifacts": []},
            },
        ],
    )

    batch_res = step_state(
        events_path=events,
        state={"goal": "test fail closed", "artifacts": []},
        observation=None,
        generate=lambda _: None,
        execute_call=lambda _: None,
    )
    assert batch_res["status"] == "failed"
    assert "could not resolve stdin source" in batch_res["outcomes"][0]["error"]


def test_consolidate_user_resolves_stdin_and_fails_closed(tmp_path):
    from toas.runtime.state_step import step_state

    events = tmp_path / ".toas" / "events.jsonl"
    events.parent.mkdir(parents=True)

    (tmp_path / "user_input.txt").write_text("user data input", encoding="utf-8")

    seen_calls = []

    def fake_user_exec(call):
        seen_calls.append(call)
        return [{"status": "completed", "stdout": f"echo: {call['args'].get('input')}"}]

    # Valid user stdin resolution
    res = step_state(
        events_path=events,
        state={"goal": "user stdin"},
        observation="run stdin",
        user_turn_digest="digest_user_stdin",
        user_tool_calls=[
            {
                "tool_name": "shell_script",
                "args": {"script": "cat"},
                "stdin": "user_input.txt",
            }
        ],
        execute_call=lambda _: None,
        execute_user_call=fake_user_exec,
        generate=lambda _: None,
    )
    assert res["status"] == "completed"
    assert seen_calls[0]["args"]["input"] == "user data input"

    # Missing user stdin resolution fails closed
    fail_res = step_state(
        events_path=events,
        state={"goal": "user stdin fail"},
        observation="run stdin fail",
        user_turn_digest="digest_user_stdin_fail",
        user_tool_calls=[
            {
                "tool_name": "shell_script",
                "args": {"script": "cat"},
                "stdin": "missing_user_file.txt",
            }
        ],
        execute_call=lambda _: None,
        execute_user_call=lambda _: None,
        generate=lambda _: None,
    )
    assert fail_res["status"] == "failed"
    assert "could not resolve stdin source" in fail_res["outcomes"][0]["error"]


def test_parse_state_response_native_tool_call_fallback(tmp_path):
    from toas.runtime.state_step import _parse_state_response_details

    # XML <function=...> + leading prose -> state_patch={} and tool_calls staged
    xml_response = (
        "Let me inspect that file first.\n\n"
        "<tool_call>\n"
        "<function=read_file>\n"
        "<parameter=path>east.txt</parameter>\n"
        "<parameter=start_line>1</parameter>\n"
        "</function>\n"
        "</tool_call>"
    )
    parsed_xml, leading_xml, trailing_xml = _parse_state_response_details(xml_response)
    assert parsed_xml == {
        "state_patch": {},
        "tool_calls": [{"tool_name": "read_file", "args": {"path": "east.txt", "start_line": 1}}],
    }
    assert leading_xml == "Let me inspect that file first."
    assert trailing_xml == ""

    # JSON <tool_call> + companion state_patch
    json_response = (
        'Prose before patch.\n{"state_patch": {"step": 2}}\n'
        '<tool_call>{"name": "shell", "arguments": {"argv": ["echo", "hi"]}}</tool_call>'
    )
    parsed_json, leading_json, _ = _parse_state_response_details(json_response)
    assert parsed_json == {
        "state_patch": {"step": 2},
        "tool_calls": [{"tool_name": "shell", "args": {"argv": ["echo", "hi"]}}],
    }
    assert leading_json == "Prose before patch."

    # Invalid <tool_call> blocks fall through and trigger >240-char preview with tail + marker
    events = tmp_path / "events.jsonl"
    long_bad = (
        "A" * 250
        + "\n<tool_call>not-json</tool_call>"
        + "\n<tool_call>[1, 2]</tool_call>"
        + '\n<tool_call>{"arguments": {}}</tool_call>'
    )
    with pytest.raises(ValueError, match=r"\.\.\..*\[contains <tool_call>\]"):
        step_state(
            events_path=events,
            state={},
            observation="go",
            generate=lambda _p: {"content": long_bad},
            execute_call=lambda _c: None,
        )
