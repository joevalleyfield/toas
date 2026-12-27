from __future__ import annotations

from pathlib import Path

import pytest

from toas import cli
from toas.graph import read_log
from toas.runtime import step_generation_runtime as sgr


def _setup_workspace(tmp_path: Path, session_content: str = "## TOAS:USER\n\nHello\n") -> Path:
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir(parents=True, exist_ok=True)
    session_file = toas_dir / "session.md"
    session_file.write_text(session_content, encoding="utf-8")
    config_file = toas_dir / "toas.toml"
    config_file.write_text(
        "[endpoint.default]\n"
        'provider = "openai-compatible"\n'
        'base_url = "http://localhost:8000/v1"\n'
        'api_key = "test-key"\n'
        "[model]\n"
        'default = "test-model"\n'
        "[shell]\n"
        'allowed_commands = ["echo", "ls"]\n',
        encoding="utf-8",
    )
    return toas_dir


def test_bounded_step_single_step_default(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _setup_workspace(tmp_path)

    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        return {
            "role": "assistant",
            "content": "Hi there! How can I help?",
            "response": {"content": "Hi there! How can I help?", "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    outcome = cli.run_step()
    assert call_count == 1
    assert outcome.completed is True
    assert outcome.turns_executed == 1
    assert outcome.quiescent is True
    assert outcome.stop_reason == "quiescent"

    events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
    msg_events = [e for e in events if e.get("role") in {"user", "assistant"}]
    assert len(msg_events) == 2
    assert msg_events[0]["content"] == "Hello"
    assert msg_events[1]["content"] == "Hi there! How can I help?"


def test_bounded_step_quiescent_early_stop(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _setup_workspace(tmp_path)

    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        return {
            "role": "assistant",
            "content": "Text only answer.",
            "response": {"content": "Text only answer.", "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    # Request max 5 turns, but assistant immediately yields with text only
    outcome = cli.run_step(max_turns=5)
    assert call_count == 1
    assert outcome.completed is True
    assert outcome.turns_executed == 1
    assert outcome.quiescent is True
    assert outcome.stop_reason == "quiescent"


@pytest.mark.parametrize(
    "tool_content",
    [
        "```yaml\n- tool_name: echo\n  args:\n    text: hello_bounded\n```",
        "```bash exec\necho hello_bounded\n```",
    ],
    ids=["yaml", "fence"],
)
def test_bounded_step_multi_turn_chaining(monkeypatch, tmp_path, tool_content):
    monkeypatch.chdir(tmp_path)
    _setup_workspace(tmp_path)

    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Turn 1: tool call
            content = tool_content
            return {
                "role": "assistant",
                "content": content,
                "response": {"content": content, "model": "test-model"},
            }
        # Turn 3: final answer after observing tool result from Turn 2
        return {
            "role": "assistant",
            "content": "The command returned hello_bounded successfully.",
            "response": {
                "content": "The command returned hello_bounded successfully.",
                "model": "test-model",
            },
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    outcome = cli.run_step(max_turns=4)
    # Turn 1: assistant tool call
    # Turn 2: tool execution (no LLM call)
    # Turn 3: assistant final text
    assert call_count == 2
    assert outcome.completed is True
    assert outcome.turns_executed == 3
    assert outcome.quiescent is True
    assert outcome.stop_reason == "quiescent"

    events = read_log(str(tmp_path / ".toas" / "events.jsonl"))
    kinds = [e.get("kind") or e.get("role") for e in events]
    assert "user" in kinds
    assert "assistant" in kinds
    assert "tool_request" in kinds
    assert "tool_result" in kinds


def test_bounded_step_safety_cap(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _setup_workspace(tmp_path)

    def fake_generate(messages, **kwargs):
        content = "```yaml\n- tool_name: echo\n  args:\n    text: repeat\n```"
        return {
            "role": "assistant",
            "content": content,
            "response": {"content": content, "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    # Model generates tool call every turn; halt after 3 turns
    outcome = cli.run_step(max_turns=3)
    assert outcome.completed is True
    assert outcome.turns_executed == 3
    assert outcome.stop_reason == "turn_limit"


def test_bounded_step_durable_parity(monkeypatch, tmp_path):
    # Run multi-step in workspace A
    ws_multi = tmp_path / "multi"
    ws_multi.mkdir()
    _setup_workspace(ws_multi)

    # Run single-step in workspace B
    ws_single = tmp_path / "single"
    ws_single.mkdir()
    _setup_workspace(ws_single)

    def fake_generate(messages, **kwargs):
        # If last message is a tool result, produce final text
        last = messages[-1]["content"] if messages else ""
        if "hello_parity" in last or "RESULT" in last or "[OK]" in last:
            return {
                "role": "assistant",
                "content": "Done with parity.",
                "response": {"content": "Done with parity.", "model": "test-model"},
            }
        content = "```yaml\n- tool_name: echo\n  args:\n    text: hello_parity\n```"
        return {
            "role": "assistant",
            "content": content,
            "response": {"content": content, "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    # Run multi-step
    monkeypatch.chdir(ws_multi)
    outcome_multi = cli.run_step(max_turns=5)
    assert outcome_multi.turns_executed == 3

    # Run single steps in ws_single, updating session.md as a user would with `>> session.md`
    monkeypatch.chdir(ws_single)
    o1 = cli.run_step()
    assert o1.turns_executed == 1
    (ws_single / ".toas" / "session.md").write_text(o1.transcript, encoding="utf-8")
    o2 = cli.run_step()
    assert o2.turns_executed == 1
    (ws_single / ".toas" / "session.md").write_text(o2.transcript, encoding="utf-8")
    o3 = cli.run_step()
    assert o3.turns_executed == 1
    (ws_single / ".toas" / "session.md").write_text(o3.transcript, encoding="utf-8")

    events_multi = read_log(str(ws_multi / ".toas" / "events.jsonl"))
    events_single = read_log(str(ws_single / ".toas" / "events.jsonl"))

    run_records_multi = [e["payload"] for e in events_multi if e.get("kind") == "run"]
    assert [r["status"] for r in run_records_multi] == ["started", "succeeded"]
    assert [e for e in events_single if e.get("kind") == "run"] == []

    kinds_multi = [e.get("kind") or e.get("role") for e in events_multi if e.get("kind") != "run"]
    kinds_single = [e.get("kind") or e.get("role") for e in events_single]
    assert kinds_multi == kinds_single


def test_bounded_step_slash_command_in_transcript(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _setup_workspace(tmp_path, session_content="## TOAS:USER\n\n/step 3\nRun task\n")

    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # Model should receive "Run task", not "/step 3"
            assert "/step" not in messages[-1]["content"]
            assert "Run task" in messages[-1]["content"]
            content = "```yaml\n- tool_name: echo\n  args:\n    text: from_slash\n```"
            return {
                "role": "assistant",
                "content": content,
                "response": {"content": content, "model": "test-model"},
            }
        return {
            "role": "assistant",
            "content": "All finished.",
            "response": {"content": "All finished.", "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    # Bare cli.run_step() with no CLI count; /step 3 in transcript should set budget to 3
    outcome = cli.run_step()
    assert outcome.completed is True
    assert outcome.turns_executed == 3
    assert outcome.quiescent is True
    assert outcome.stop_reason == "quiescent"


def test_bounded_step_cli_precedence_over_transcript(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _setup_workspace(tmp_path, session_content="## TOAS:USER\n\n/step 10\nRun infinite tool\n")

    def fake_generate(messages, **kwargs):
        content = "```yaml\n- tool_name: echo\n  args:\n    text: loop\n```"
        return {
            "role": "assistant",
            "content": content,
            "response": {"content": content, "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    # Transcript specifies /step 10, but CLI specifies max_turns=2
    # CLI count takes unconditional precedence!
    outcome = cli.run_step(max_turns=2)
    assert outcome.completed is True
    assert outcome.turns_executed == 2
    assert outcome.stop_reason == "turn_limit"


def test_bounded_step_operator_command_dispatch(tmp_path):
    from toas.config import OperatorConfig
    from toas.runtime.operator_commands import execute_operator_command

    config = OperatorConfig()
    nodes = execute_operator_command(
        "step",
        ["5"],
        execute=lambda *a, **k: None,
        events=[],
        working=[{"role": "user", "content": "/step 5"}],
        transcript="",
        command_cwd=str(tmp_path),
        previous_command_cwd=None,
        workspace_mode="free",
        workspace_roots=[str(tmp_path)],
        config=config,
    )
    assert len(nodes) == 1
    assert "[STEP] budget: 5" in nodes[0]["content"]

    # Invalid count returns usage
    nodes_err = execute_operator_command(
        "step",
        ["abc"],
        execute=lambda *a, **k: None,
        events=[],
        working=[{"role": "user", "content": "/step abc"}],
        transcript="",
        command_cwd=str(tmp_path),
        previous_command_cwd=None,
        workspace_mode="free",
        workspace_roots=[str(tmp_path)],
        config=config,
    )
    assert len(nodes_err) == 1
    assert "usage: /step [N]" in nodes_err[0]["content"]


def test_bounded_step_user_consequence_continues_to_assistant(
    monkeypatch, tmp_path, python_command
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    command = python_command("print('hello_user')")
    _setup_workspace(tmp_path, session_content=f"## TOAS:USER\n\n$ {command}\n")

    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        assert "hello_user" in messages[-1]["content"]
        return {
            "role": "assistant",
            "content": "I see the output hello_user.",
            "response": {"content": "I see the output hello_user.", "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    outcome = cli.run_step(max_turns=3)
    assert call_count == 1
    assert outcome.completed is True
    assert outcome.turns_executed == 2
    assert outcome.quiescent is True
    assert outcome.stop_reason == "quiescent"


def test_bounded_step_ignores_error_text_in_prose_and_successful_tool_output(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    _setup_workspace(tmp_path)

    call_count = 0

    def fake_generate(messages, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            content = (
                "error: investigating [ERROR] markers in logs\n\n"
                "```yaml\n"
                "- tool_name: echo\n"
                "  args:\n"
                '    text: "[ERROR] simulated log line\\nerror: benign output"\n'
                "```"
            )
            return {
                "role": "assistant",
                "content": content,
                "response": {"content": content, "model": "test-model"},
            }
        final = "error: none found; [ERROR] was only log data."
        return {
            "role": "assistant",
            "content": final,
            "response": {"content": final, "model": "test-model"},
        }

    monkeypatch.setattr(sgr, "generate_assistant_message", fake_generate)

    outcome = cli.run_step(max_turns=4)
    assert call_count == 2
    assert outcome.completed is True
    assert outcome.quiescent is True
    assert outcome.stop_reason == "quiescent"
    assert outcome.error is None
    assert outcome.turns_executed == 3


def test_bounded_step_classifies_structured_tool_auth_and_slash_errors(monkeypatch, tmp_path):
    from toas.operator_api import StepError, step_bounded

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    _setup_workspace(tmp_path)

    # Model-recoverable non-shell tool failure (missing file) feeds back in offline mode
    read_requests: list[list[dict]] = []
    tool_recovered = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args: {path: does-not-exist.txt}\n```\n",
        generate=lambda messages: (
            read_requests.append(messages),
            {"role": "assistant", "content": "Recovered from missing read_file target."},
        )[1],
    )
    assert tool_recovered.completed is True
    assert tool_recovered.stop_reason == "quiescent"
    assert tool_recovered.error is None
    assert "Retry failed operation" not in (tool_recovered.rendered_text or "")
    assert len(read_requests) == 1
    assert "[ERROR] read_file:" in read_requests[0][-1]["content"]

    # Budget cutoff on 1-turn offline run surfaces recoverable=True without staging interactive retry
    tool_cutoff = step_bounded(
        max_turns=1,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args: {path: does-not-exist.txt}\n```\n",
        generate=lambda _m: pytest.fail("budget-cutoff step must not invoke model"),
    )
    assert tool_cutoff.completed is False
    assert tool_cutoff.stop_reason == "error"
    assert isinstance(tool_cutoff.error, StepError)
    assert tool_cutoff.error.kind == "command_error"
    assert tool_cutoff.error.recoverable is True
    assert "Retry failed operation" not in (tool_cutoff.rendered_text or "")

    # Policy ExecutableGrantDenied stays Layer-3 authorization even when pause_on_grant_denial=False
    (tmp_path / ".toas" / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False)\n",
        encoding="utf-8",
    )
    grant_auth_err = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```yaml\n- tool_name: python_script\n  args: {script: 'print(1)'}\n```\n",
        generate=lambda _m: pytest.fail("policy grant denial must not invoke model"),
    )
    assert grant_auth_err.completed is False
    assert grant_auth_err.stop_reason == "error"
    assert isinstance(grant_auth_err.error, StepError)
    assert grant_auth_err.error.kind == "authorization"
    assert grant_auth_err.error.recoverable is False
    (tmp_path / ".toas" / "policy.py").unlink()

    # Assistant near-miss malformed YAML and unsupported executable fence recover in offline mode
    for bad_turn, expected_err in [
        (
            "```yaml\noperation:\n  invalid: [\n```",
            "[ERROR] callable-looking assistant block is not valid YAML",
        ),
        ("```ruby exec\nputs 'hi'\n```", "[ERROR] executable fence `ruby exec`:"),
    ]:
        seen: list[list[dict]] = []
        recovered_syntax = step_bounded(
            max_turns=2,
            offline=True,
            session_text=f"## TOAS:ASSISTANT\n\n{bad_turn}\n",
            generate=lambda messages, _seen=seen: (
                _seen.append(messages),
                {"role": "assistant", "content": "Fixed formatting."},
            )[1],
        )
        assert recovered_syntax.completed is True
        assert recovered_syntax.stop_reason == "quiescent"
        assert len(seen) == 1
        assert expected_err in seen[0][-1]["content"]

    # Layer-3 authorization block (disallowed shell command) is not recoverable even in offline mode
    auth_err = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```yaml\n- tool_name: shell\n  args: {argv: [rm, -rf, tmp]}\n```\n",
        generate=lambda _m: pytest.fail("authorization block must not invoke model"),
    )
    assert auth_err.completed is False
    assert auth_err.stop_reason == "error"
    assert isinstance(auth_err.error, StepError)
    assert auth_err.error.kind == "authorization"
    assert auth_err.error.recoverable is False

    # bash exec (shell_script) authorization block stays non-recoverable, while nonzero exit recovers
    bash_auth_err = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```bash exec\nrm -rf tmp\n```\n",
        generate=lambda _m: pytest.fail("bash exec authorization block must not invoke model"),
    )
    assert bash_auth_err.completed is False
    assert bash_auth_err.stop_reason == "error"
    assert isinstance(bash_auth_err.error, StepError)
    assert bash_auth_err.error.kind == "authorization"
    assert bash_auth_err.error.recoverable is False

    seen_requests: list[list[dict]] = []
    bash_recovered = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```bash exec\nls absent-bounded-fixture\n```\n",
        generate=lambda messages: (
            seen_requests.append(messages),
            {"role": "assistant", "content": "Recovered from bash exec failure."},
        )[1],
    )
    assert bash_recovered.completed is True
    assert bash_recovered.stop_reason == "quiescent"
    assert bash_recovered.error is None
    assert len(seen_requests) == 1
    assert "[ERROR] shell_script: exit=" in seen_requests[0][-1]["content"]

    # Payload-less slash command error
    slash_err = step_bounded(
        max_turns=2,
        session_text="## TOAS:USER\n\n/shell invalid-subcommand\n",
        generate=lambda _m: pytest.fail("slash command error must not invoke model"),
    )
    assert slash_err.completed is False
    assert slash_err.stop_reason == "error"
    assert isinstance(slash_err.error, StepError)
    assert slash_err.error.kind == "step_error"
    assert slash_err.error.recoverable is False
    assert slash_err.error.startswith("[ERROR]")


@pytest.mark.parametrize("error_class", ["permanent", "transient"])
def test_bounded_step_offline_surfaces_structured_generation_failure(
    monkeypatch, tmp_path, error_class
):
    from toas.llm import PermanentGenerationError, TransientGenerationError
    from toas.operator_api import StepError, step_bounded
    from toas.runtime.model_invocation_contracts import TerminalGenerationFailure

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    _setup_workspace(tmp_path)
    monkeypatch.setattr("toas.runtime.step_generation_runtime.time.sleep", lambda _s: None)

    exc_type = PermanentGenerationError if error_class == "permanent" else TransientGenerationError

    def failing_generate(messages, **kwargs):
        raise exc_type(f"simulated {error_class} failure")

    monkeypatch.setattr(sgr, "generate_assistant_message", failing_generate)

    # Offline mode returns a structured StepOutcome instead of tearing down via SystemExit
    outcome = step_bounded(max_turns=2, offline=True)
    assert outcome.completed is False
    assert outcome.quiescent is False
    assert outcome.stop_reason == "generation_error"
    assert isinstance(outcome.error, StepError)
    assert outcome.error.kind == "generation_error"
    assert outcome.error.recoverable is False
    assert outcome.error.error_class == error_class

    # Non-offline mode still raises TerminalGenerationFailure carrying structured fields
    with pytest.raises(TerminalGenerationFailure) as exc_info:
        step_bounded(max_turns=2, offline=False)
    assert getattr(exc_info.value, "error_class", None) == error_class
    assert getattr(exc_info.value, "attempt", 0) >= 1
    assert getattr(exc_info.value, "max_attempts", 0) >= 1
