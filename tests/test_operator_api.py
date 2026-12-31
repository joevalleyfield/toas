import json
import re

import pytest

import toas.operator_api as operator_api_mod
from toas.decision_messages import LocalDecisionInbox
from toas.operator_api import (
    StepError,
    StepOutcome,
    ancestry_lines,
    bind_surface,
    diff_lines,
    heads_lines,
    history_lines,
    llm_input_messages,
    prompt_list_lines,
    prompt_text,
    publish_command_decision,
    select_surface,
    session_path_text,
    step_bounded,
    step_once,
    surface_lines,
    transcript_text,
)


def _write_events(path, lines):
    path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")


def _write_duplicate_id_history(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        path,
        [
            '{"id":"n1","parent":null,"role":"user","content":"first","metadata":{}}',
            '{"id":"n2","parent":"n1","role":"assistant","content":"child","metadata":{}}',
            '{"id":"n1","parent":"n2","role":"user","content":"duplicate","metadata":{}}',
        ],
    )


def _write_cross_source_same_local_id_history(path):
    segments_dir = path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold root","metadata":{}}\n',
        encoding="utf-8",
    )
    path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )


def test_step_once_calls_cli_session_runner(monkeypatch):
    called = {"n": 0}

    def fake_run_step(*, generate_override=None):
        assert generate_override is None
        called["n"] += 1

    out = step_once(run_step_fn=fake_run_step)

    assert called["n"] == 1
    assert out == StepOutcome(completed=True)


def test_step_once_forwards_generate_and_preview_response():
    seen = {}

    def fake_run_step(**kwargs):
        seen.update(kwargs)

    gen = lambda _m: {}
    step_once(generate=gen, preview_response=True, run_step_fn=fake_run_step)
    assert seen["generate_override"] is gen
    assert seen["preview_response"] is True


@pytest.mark.parametrize(
    ("mode", "offline", "count", "multi_operation", "recover"),
    [
        (None, False, 2, False, False),
        (None, True, 2, False, True),
        ("enabled", False, 2, False, True),
        ("disabled", True, 2, False, False),
        (None, True, 1, False, False),
        (None, True, 2, True, True),
        (None, False, 2, True, False),
        (None, True, 1, True, False),
        ("disabled", True, 2, True, False),
    ],
)
def test_bounded_command_failure_feedback(
    tmp_path, monkeypatch, mode, offline, count, multi_operation, recover
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    config = '[shell]\nallowed = ["ls"]\n'
    if mode is not None:
        config += f'[runtime]\ncommand_error_recovery = "{mode}"\n'
    (workspace / "config.toml").write_text(config)
    operations = "- tool_name: shell\n  args: {argv: [ls, absent-feedback-fixture]}\n"
    if multi_operation:
        operations = (
            "- tool_name: echo\n  args: {text: completed-prefix}\n"
            + operations
            + "- tool_name: echo\n  args: {text: later-operation}\n"
        )
    transcript = f"## TOAS:ASSISTANT\n\n```yaml\n{operations}```\n"
    requests = []

    def generate(messages):
        requests.append(messages)
        return {"role": "assistant", "content": "I will take a different approach."}

    outcome = step_bounded(
        max_turns=count, offline=offline, session_text=transcript, generate=generate
    )
    assert outcome.stop_reason == ("quiescent" if recover else "error")
    assert outcome.turns_executed == (2 if recover else 1)
    if recover:
        assert outcome.error is None
    else:
        assert isinstance(outcome.error, StepError)
        assert outcome.error.kind == "command_error"
        assert outcome.error.recoverable is True
    assert "[ERROR] exec: exit=" in outcome.transcript
    assert "absent-feedback-fixture" in outcome.transcript
    assert len(requests) == int(recover)
    if recover:
        assert "[ERROR] exec: exit=" in requests[0][-1]["content"]
        assert "absent-feedback-fixture" in requests[0][-1]["content"]
        if multi_operation:
            feedback = "\n".join(
                message["content"] for message in requests[0] if message["role"] == "user"
            )
            assert feedback.index("completed-prefix") < feedback.index("[ERROR] exec:")
            assert "later-operation" not in feedback
    records = [json.loads(line) for line in (workspace / "events.jsonl").read_text().splitlines()]
    results = [record["payload"] for record in records if record.get("kind") == "tool_result"]
    assert [result["ok"] for result in results] == ([True, False] if multi_operation else [False])
    assert "later-operation" not in outcome.rendered_text


@pytest.mark.parametrize(
    ("fence_body", "mode", "offline", "count", "multi_fence", "recover"),
    [
        ("```bash exec\nls absent-feedback-fixture\n```", None, True, 2, False, True),
        ("```bash\n# toas: exec\nls absent-feedback-fixture\n```", None, True, 2, False, True),
        ("```bash exec\nls absent-feedback-fixture\n```", None, False, 2, False, False),
        ("```bash exec\nls absent-feedback-fixture\n```", "enabled", False, 2, False, True),
        ("```bash exec\nls absent-feedback-fixture\n```", "disabled", True, 2, False, False),
        ("```bash exec\nls absent-feedback-fixture\n```", None, True, 1, False, False),
        ("```bash exec\nls absent-feedback-fixture\n```", None, True, 2, True, True),
        ("```bash exec\nls absent-feedback-fixture\n```", "disabled", True, 2, True, False),
    ],
)
def test_bounded_bash_exec_command_failure_feedback(
    tmp_path, monkeypatch, fence_body, mode, offline, count, multi_fence, recover
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    config = '[shell]\nallowed = ["ls"]\n'
    if mode is not None:
        config += f'[runtime]\ncommand_error_recovery = "{mode}"\n'
    (workspace / "config.toml").write_text(config, encoding="utf-8")
    transcript = f"## TOAS:ASSISTANT\n\n{fence_body}\n"
    if multi_fence:
        transcript = (
            "## TOAS:ASSISTANT\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"completed-prefix"}}\n```\n\n'
            f"{fence_body}\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"later-operation"}}\n```\n'
        )
    requests = []

    def generate(messages):
        requests.append(messages)
        return {"role": "assistant", "content": "I will take a different approach."}

    outcome = step_bounded(
        max_turns=count, offline=offline, session_text=transcript, generate=generate
    )
    assert outcome.stop_reason == ("quiescent" if recover else "error")
    assert outcome.turns_executed == (2 if recover else 1)
    if recover:
        assert outcome.error is None
    else:
        assert isinstance(outcome.error, StepError)
        assert outcome.error.kind == "command_error"
        assert outcome.error.recoverable is True
    assert "[ERROR] shell_script: exit=" in outcome.transcript
    assert "absent-feedback-fixture" in outcome.transcript
    assert len(requests) == int(recover)
    if recover:
        assert "[ERROR] shell_script: exit=" in requests[0][-1]["content"]
        assert "absent-feedback-fixture" in requests[0][-1]["content"]
        if multi_fence:
            feedback = "\n".join(
                message["content"] for message in requests[0] if message["role"] == "user"
            )
            assert feedback.index("completed-prefix") < feedback.index("[ERROR] shell_script:")
            assert "later-operation" not in feedback
    records = [json.loads(line) for line in (workspace / "events.jsonl").read_text().splitlines()]
    results = [record["payload"] for record in records if record.get("kind") == "tool_result"]
    assert [result["ok"] for result in results] == ([True, False] if multi_fence else [False])
    assert "later-operation" not in outcome.rendered_text


def test_bounded_bash_exec_preserves_non_recoverable_and_continued_boundaries(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "config.toml").write_text('[shell]\nallowed = ["ls"]\n', encoding="utf-8")

    auth_outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:ASSISTANT\n\n```bash exec\nrm -rf tmp\n```\n",
        generate=lambda _m: pytest.fail("authorization denial must not invoke model"),
    )
    assert auth_outcome.stop_reason == "error"
    assert isinstance(auth_outcome.error, StepError)
    assert auth_outcome.error.kind == "authorization"
    assert auth_outcome.error.recoverable is False

    read_requests: list[list[dict]] = []
    read_outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text='## TOAS:ASSISTANT\n\n```json exec\n{"tool_name":"read_file","args":{"path":"missing.txt"}}\n```\n',
        generate=lambda messages: (
            read_requests.append(messages),
            {"role": "assistant", "content": "Recovered from missing file."},
        )[1],
    )
    assert read_outcome.stop_reason == "quiescent"
    assert read_outcome.error is None
    assert "Retry failed operation" not in (read_outcome.rendered_text or "")
    assert len(read_requests) == 1
    assert "[ERROR] read_file:" in read_requests[0][-1]["content"]

    for continued_session in (
        (
            "## TOAS:ASSISTANT\n\n"
            "```bash exec continue_on_error=true\nls absent-continued-fixture\n```\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"continued-suffix"}}\n```\n'
        ),
        (
            "## TOAS:ASSISTANT\n\n"
            "```yaml\n"
            "- tool_name: read_file\n"
            "  continue_on_error: true\n"
            "  args: {path: missing.txt}\n"
            "- tool_name: echo\n"
            "  args: {text: continued-suffix}\n"
            "```\n"
        ),
    ):
        continued_requests: list[list[dict]] = []
        continued_outcome = step_bounded(
            max_turns=2,
            offline=True,
            session_text=continued_session,
            generate=lambda messages, _reqs=continued_requests: (
                _reqs.append(messages),
                {"role": "assistant", "content": "Handled continued failure and suffix."},
            )[1],
        )
        assert continued_outcome.stop_reason == "quiescent"
        assert continued_outcome.turns_executed == 2
        assert continued_outcome.error is None
        assert "Retry failed operation" not in (continued_outcome.rendered_text or "")
        assert "continued-suffix" in (continued_outcome.rendered_text or "")
        assert len(continued_requests) == 1
        feedback = "\n".join(
            msg["content"] for msg in continued_requests[0] if msg["role"] == "user"
        )
        assert "[ERROR]" in feedback
        assert "[OK] echo: continued-suffix" in feedback
        assert feedback.index("[ERROR]") < feedback.index("[OK] echo: continued-suffix")


@pytest.mark.parametrize(
    "session_text",
    [
        (
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: read_file\n  continue_on_error: true\n  args: {path: missing1.txt}\n"
            "- tool_name: read_file\n  args: {path: missing2.txt}\n"
            "```\n"
        ),
        (
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "continue_on_error: true\n"
            "pending_tools:\n"
            "  - tool_name: echo\n    args: {text: prefix-ok}\n"
            "  - tool_name: read_file\n    args: {path: missing1.txt}\n"
            "  - tool_name: echo\n    args: {text: suffix-ok}\n"
            "```\n"
        ),
        (
            "## TOAS:ASSISTANT\n\n"
            "```bash exec continue_on_error=true\nls absent-fence-1\n```\n\n"
            "```python exec continue_on_error=true\nimport sys; print('py-err', file=sys.stderr); sys.exit(2)\n```\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"fence-suffix-ok"}}\n```\n'
        ),
        (
            "## TOAS:ASSISTANT\n\n"
            "```ruby exec\nputs 'unsupported'\n```\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"after-unsupported"}}\n```\n'
        ),
        (
            "## TOAS:ASSISTANT\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"before-unsupported"}}\n```\n\n'
            "```ruby exec\nputs 'unsupported'\n```\n"
        ),
    ],
    ids=[
        "yaml_two_failures",
        "yaml_plan_wide_success_fail_success",
        "multi_fence_bash_python_json",
        "mixed_unsupported_then_valid",
        "mixed_valid_then_unsupported",
    ],
)
def test_bounded_offline_recovers_continued_multi_op_and_mixed_candidate_turns(
    tmp_path, monkeypatch, session_text
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "config.toml").write_text('[shell]\nallowed = ["ls"]\n', encoding="utf-8")
    requests: list[list[dict]] = []

    outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text=session_text,
        generate=lambda msgs: (
            requests.append(msgs),
            {"role": "assistant", "content": "Recovered all."},
        )[1],
    )
    assert outcome.stop_reason == "quiescent"
    assert outcome.turns_executed == 2
    assert outcome.error is None
    assert "Retry failed operation" not in (outcome.rendered_text or "")
    assert "/heal" not in (outcome.rendered_text or "")
    assert len(requests) == 1
    feedback = "\n".join(msg["content"] for msg in requests[0] if msg["role"] == "user")
    assert "[ERROR]" in feedback
    if "before-unsupported" in session_text:
        assert feedback.index("[OK] echo: before-unsupported") < feedback.index(
            "[ERROR] executable fence `ruby exec`"
        )
    if "after-unsupported" in session_text:
        assert feedback.index("[ERROR] executable fence `ruby exec`") < feedback.index(
            "[OK] echo: after-unsupported"
        )
    if "prefix-ok" in session_text:
        assert (
            feedback.index("prefix-ok")
            < feedback.index("[ERROR] read_file:")
            < feedback.index("suffix-ok")
        )


def test_bounded_offline_continued_plan_does_not_replay_and_respects_boundaries(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "config.toml").write_text('[shell]\nallowed = ["ls"]\n', encoding="utf-8")
    (tmp_path / "edit.txt").write_text("    hello\n", encoding="utf-8")
    counter = tmp_path / "side_effect.log"

    # 1. Side-effecting continued plan with replace_block (no /heal) + success: runs once, no replay on turn 2
    side_effect_session = (
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: python_script\n"
        "  continue_on_error: true\n"
        "  args:\n"
        "    script: \"open('side_effect.log', 'a').write('prefix\\\\n')\"\n"
        "- tool_name: replace_block\n"
        "  continue_on_error: true\n"
        "  args:\n"
        "    path: edit.txt\n"
        "    search_block: 'missing_line'\n"
        "    replacement_block: 'new_line'\n"
        "    match_mode: strict\n"
        "- tool_name: python_script\n"
        "  args:\n"
        "    script: \"open('side_effect.log', 'a').write('suffix\\\\n')\"\n"
        "```\n"
    )
    requests: list[list[dict]] = []
    outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text=side_effect_session,
        generate=lambda msgs: (
            requests.append(msgs),
            {"role": "assistant", "content": "Done without replay."},
        )[1],
    )
    assert outcome.stop_reason == "quiescent"
    assert "/heal" not in (outcome.rendered_text or "")
    assert "Retry failed operation" not in (outcome.rendered_text or "")
    assert counter.read_text(encoding="utf-8") == "prefix\nsuffix\n"
    assert len(requests) == 1
    feedback = "\n".join(msg["content"] for msg in requests[0] if msg["role"] == "user")
    assert "[ERROR] replace_block:" in feedback

    # 2. Uncontinued second op inside candidate 1 stops before candidate 2, and uncontinued bash stops before ruby exec
    for mixed_stop_session in (
        (
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: read_file\n  continue_on_error: true\n  args: {path: missing1.txt}\n"
            "- tool_name: read_file\n  args: {path: missing2.txt}\n"
            "```\n\n"
            "```yaml\n- tool_name: echo\n  args: {text: candidate2-should-not-run}\n```\n"
        ),
        (
            "## TOAS:ASSISTANT\n\n"
            "```bash exec\nls absent-uncontinued\n```\n\n"
            "```ruby exec\nputs 'should-not-emit'\n```\n"
        ),
    ):
        stop_requests: list[list[dict]] = []
        stop_outcome = step_bounded(
            max_turns=2,
            offline=True,
            session_text=mixed_stop_session,
            generate=lambda msgs, _reqs=stop_requests: (
                _reqs.append(msgs),
                {"role": "assistant", "content": "Observed stop boundary."},
            )[1],
        )
        assert stop_outcome.stop_reason == "quiescent"
        assert "candidate2-should-not-run" not in (stop_outcome.rendered_text or "")
        assert "executable fence `ruby exec`" not in (stop_outcome.rendered_text or "")

    # 3. Layer-3 authorization wins over earlier recoverable failure in same plan or multi-fence turn
    for auth_session, expect_stopped in (
        (
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: read_file\n  continue_on_error: true\n  args: {path: missing.txt}\n"
            "- tool_name: shell\n  args: {argv: [rm, -rf, tmp]}\n"
            "- tool_name: echo\n  args: {text: should-not-run}\n"
            "```\n",
            True,
        ),
        (
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: read_file\n  continue_on_error: true\n  args: {path: missing.txt}\n"
            "- tool_name: shell\n  continue_on_error: true\n  args: {argv: [rm, -rf, tmp]}\n"
            "- tool_name: echo\n  args: {text: should-not-run}\n"
            "```\n",
            False,
        ),
        (
            "## TOAS:ASSISTANT\n\n"
            "```bash exec continue_on_error=true\nls absent-before-auth\n```\n\n"
            "```bash exec\nrm -rf tmp\n```\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"should-not-run"}}\n```\n',
            True,
        ),
    ):
        auth_outcome = step_bounded(
            max_turns=2,
            offline=True,
            session_text=auth_session,
            generate=lambda _m: pytest.fail(
                "Layer-3 authorization inside continued plan must not call model"
            ),
        )
        assert auth_outcome.stop_reason == "error"
        assert isinstance(auth_outcome.error, StepError)
        assert auth_outcome.error.kind == "authorization"
        assert auth_outcome.error.recoverable is False
        assert (
            "[OK] echo: should-not-run" not in (auth_outcome.rendered_text or "")
        ) is expect_stopped

    # 4. Layer-3 grant_denial wins over earlier recoverable failure when pause_on_grant_denial=True
    (workspace / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(prefix_matchers={'ls': (lambda _argv: False,)})\n",
        encoding="utf-8",
    )
    grant_outcome = step_bounded(
        max_turns=2,
        offline=True,
        pause_on_grant_denial=True,
        session_text=(
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: read_file\n  continue_on_error: true\n  args: {path: missing.txt}\n"
            "- tool_name: shell\n  continue_on_error: true\n  args: {argv: [ls, '.']}\n"
            "- tool_name: echo\n  args: {text: after-grant}\n"
            "```\n"
        ),
        generate=lambda _m: pytest.fail("grant_denial must pause without calling model"),
    )
    assert grant_outcome.stop_reason == "blocked"
    assert isinstance(grant_outcome.error, StepError)
    assert grant_outcome.error.kind == "grant_denial"
    assert grant_outcome.error.recoverable is False
    assert "after-grant" not in (grant_outcome.rendered_text or "")
    (workspace / "policy.py").unlink()

    # 5. Interactive (offline=False) and disabled recovery keep retry staging without replaying executed suffix
    continued_yaml = (
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: read_file\n  continue_on_error: true\n  args: {path: missing.txt}\n"
        "- tool_name: echo\n  args: {text: already-executed-suffix}\n"
        "```\n"
    )
    interactive_outcome = step_bounded(
        max_turns=2,
        offline=False,
        session_text=continued_yaml,
        generate=lambda _m: pytest.fail("interactive mode must not feed back non-shell failure"),
    )
    assert interactive_outcome.stop_reason == "error"
    assert isinstance(interactive_outcome.error, StepError)
    assert interactive_outcome.error.recoverable is False
    assert "already-executed-suffix" in (interactive_outcome.rendered_text or "")
    assert "Retry failed operation" in (interactive_outcome.rendered_text or "")
    assert "Remaining forward plan" not in (interactive_outcome.rendered_text or "")

    (workspace / "config.toml").write_text(
        '[shell]\nallowed = ["ls"]\n[runtime]\ncommand_error_recovery = "disabled"\n',
        encoding="utf-8",
    )
    disabled_outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text=continued_yaml,
        generate=lambda _m: pytest.fail("command_error_recovery=disabled must not call model"),
    )
    assert disabled_outcome.stop_reason == "error"
    assert isinstance(disabled_outcome.error, StepError)
    assert disabled_outcome.error.recoverable is False
    assert "Retry failed operation" in (disabled_outcome.rendered_text or "")
    assert "Remaining forward plan" not in (disabled_outcome.rendered_text or "")
    (workspace / "config.toml").write_text('[shell]\nallowed = ["ls"]\n', encoding="utf-8")

    # 6. Budget cutoff (max_turns=1) surfaces recoverable=True without interactive retry staging
    cutoff_outcome = step_bounded(
        max_turns=1,
        offline=True,
        session_text=continued_yaml,
        generate=lambda _m: pytest.fail("max_turns=1 must not call model"),
    )
    assert cutoff_outcome.stop_reason == "error"
    assert isinstance(cutoff_outcome.error, StepError)
    assert cutoff_outcome.error.kind == "command_error"
    assert cutoff_outcome.error.recoverable is True
    assert "Retry failed operation" not in (cutoff_outcome.rendered_text or "")


@pytest.mark.parametrize(
    ("tool_case", "expected_error_prefix"),
    [
        (
            "- tool_name: read_file\n  args: {path: missing.txt}\n",
            "[ERROR] read_file:",
        ),
        (
            "- tool_name: replace_block\n  args:\n    path: target.txt\n    search_block: \"hello\\nline_two\"\n    replacement_block: 'updated'\n    match_mode: strict\n",
            "[ERROR] replace_block:",
        ),
        (
            "- tool_name: apply_patch\n  args:\n    atomic: false\n    patch: |\n      *** Begin Patch\n      *** Update File: target.txt\n      @@\n      -    hello\n      +    hello_patched\n      *** Update File: target.txt\n      @@\n      -definitely_missing_hunk\n      +nope\n      *** End Patch\n",
            "[ERROR] apply_patch:",
        ),
        (
            "- tool_name: write_file\n  args:\n    path: target.txt\n    content: 'overwrite without force'\n",
            "[ERROR] write_file:",
        ),
        (
            "- tool_name: search\n  args: {query: '(', regex: true}\n",
            "[ERROR] search:",
        ),
        (
            "- tool_name: find\n  args: {path: missing_dir}\n",
            "[ERROR] find:",
        ),
        (
            "- tool_name: python_script\n  args: {script: 'import sys; print(\"py_err\", file=sys.stderr); sys.exit(2)'}\n",
            "[ERROR] python_script:",
        ),
        (
            "- tool_name: powershell_script\n  args: {script: 'Write-Output 1', runtime: ['definitely-missing-pwsh-xyz']}\n",
            "[ERROR] powershell_script:",
        ),
        (
            "- tool_name: interpreter_script\n  args: {language: custom, runtime: ['definitely-missing-interp-xyz'], script: '1'}\n",
            "[ERROR] interpreter_script:",
        ),
        (
            "- tool_name: unknown_tool_xyz\n  args: {}\n",
            "[ERROR] unknown_tool_xyz:",
        ),
        (
            "- tool_name: read_file\n  args: {}\n",
            "[ERROR] read_file:",
        ),
        (
            "- tool_name: exec\n  args: {argv: ['definitely_missing_exe_xyz']}\n",
            "[ERROR] exec:",
        ),
    ],
    ids=[
        "read_file",
        "replace_block",
        "apply_patch_partial",
        "write_file",
        "search",
        "find",
        "python_script",
        "powershell_script",
        "interpreter_script",
        "unknown_tool",
        "validation_missing_arg",
        "exec_launch_failure",
    ],
)
def test_bounded_offline_recovers_all_non_shell_and_launch_tool_errors(
    tmp_path, monkeypatch, tool_case, expected_error_prefix
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "config.toml").write_text(
        '[shell]\nallowed = ["definitely_missing_exe_xyz"]\n', encoding="utf-8"
    )
    (tmp_path / "target.txt").write_text("    hello\n    line_two\n", encoding="utf-8")

    operations = (
        "- tool_name: echo\n  args: {text: completed-prefix}\n"
        + tool_case
        + "- tool_name: echo\n  args: {text: later-operation}\n"
    )
    transcript = f"## TOAS:ASSISTANT\n\n```yaml\n{operations}```\n"
    requests: list[list[dict]] = []

    def generate(messages):
        requests.append(messages)
        return {"role": "assistant", "content": "Self-corrected from tool error."}

    outcome = step_bounded(max_turns=2, offline=True, session_text=transcript, generate=generate)
    assert outcome.stop_reason == "quiescent"
    assert outcome.turns_executed == 2
    assert outcome.error is None
    assert "Retry failed operation" not in (outcome.rendered_text or "")
    assert "## TOAS:USER\n\n/heal " not in (outcome.rendered_text or "")
    assert "later-operation" not in (outcome.rendered_text or "")
    assert len(requests) == 1
    feedback = "\n".join(msg["content"] for msg in requests[0] if msg["role"] == "user")
    assert "completed-prefix" in feedback
    assert expected_error_prefix in feedback
    assert feedback.index("completed-prefix") < feedback.index(expected_error_prefix)
    assert "later-operation" not in feedback

    records = [
        json.loads(line)
        for line in (workspace / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    results = [record["payload"] for record in records if record.get("kind") == "tool_result"]
    assert [result["ok"] for result in results] == [True, False]


def test_bounded_multi_fence_non_shell_failure_stops_later_fences_and_feeds_back(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / ".toas").mkdir()
    transcript = (
        "## TOAS:ASSISTANT\n\n"
        '```json exec\n{"tool_name":"echo","args":{"text":"fence-prefix"}}\n```\n\n'
        '```json exec\n{"tool_name":"read_file","args":{"path":"missing.txt"}}\n```\n\n'
        '```json exec\n{"tool_name":"echo","args":{"text":"fence-later"}}\n```\n'
    )
    requests: list[list[dict]] = []

    outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text=transcript,
        generate=lambda msgs: (
            requests.append(msgs),
            {"role": "assistant", "content": "Handled fence failure."},
        )[1],
    )
    assert outcome.stop_reason == "quiescent"
    assert outcome.turns_executed == 2
    assert "fence-later" not in (outcome.rendered_text or "")
    assert "Retry failed operation" not in (outcome.rendered_text or "")
    assert len(requests) == 1
    feedback = "\n".join(msg["content"] for msg in requests[0] if msg["role"] == "user")
    assert "fence-prefix" in feedback
    assert "[ERROR] read_file:" in feedback
    assert feedback.index("fence-prefix") < feedback.index("[ERROR] read_file:")


@pytest.mark.parametrize(
    ("mode", "offline", "max_turns", "expect_recover", "expect_retry_staged"),
    [
        (None, True, 2, True, False),
        ("enabled", False, 2, True, False),
        (None, False, 2, False, True),
        ("disabled", True, 2, False, True),
        ("enabled", False, 1, False, True),
        (None, False, 1, False, True),
    ],
)
def test_non_shell_recovery_config_and_interactive_single_step_matrix(
    tmp_path, monkeypatch, mode, offline, max_turns, expect_recover, expect_retry_staged
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    if mode is not None:
        (workspace / "config.toml").write_text(
            f'[runtime]\ncommand_error_recovery = "{mode}"\n', encoding="utf-8"
        )
    transcript = (
        "## TOAS:ASSISTANT\n\n```yaml\n- tool_name: read_file\n  args: {path: absent.txt}\n```\n"
    )
    requests: list[list[dict]] = []

    outcome = step_bounded(
        max_turns=max_turns,
        offline=offline,
        session_text=transcript,
        generate=lambda msgs: (
            requests.append(msgs),
            {"role": "assistant", "content": "Recovered."},
        )[1],
    )
    assert outcome.stop_reason == ("quiescent" if expect_recover else "error")
    assert len(requests) == int(expect_recover)
    assert ("Retry failed operation" in (outcome.rendered_text or "")) is expect_retry_staged


def test_user_authored_non_shell_tool_failure_remains_non_recoverable_offline(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / ".toas").mkdir()
    outcome = step_bounded(
        max_turns=2,
        offline=True,
        session_text="## TOAS:USER\n\n```yaml\n- tool_name: read_file\n  args: {path: absent.txt}\n```\n",
        generate=lambda _m: pytest.fail("user-authored tool error must not invoke model"),
    )
    assert outcome.stop_reason == "error"
    assert isinstance(outcome.error, StepError)
    assert outcome.error.kind == "tool_error"
    assert outcome.error.recoverable is False


def test_bounded_offline_multiline_error_recovery_preserves_subsequent_assistant_turns(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    (tmp_path / ".toas").mkdir()
    target = tmp_path / "target.py"
    target.write_text("    def f():\n        return 1\n", encoding="utf-8")
    transcript = (
        "## TOAS:USER\n\nUpdate target.py.\n\n"
        "## TOAS:ASSISTANT\n\n```yaml\n"
        "- tool_name: replace_block\n"
        '  args:\n    path: target.py\n    search_block: "def f():\\n    return 1"\n'
        '    replacement_block: "def f():\\n    return 2"\n    match_mode: strict\n'
        "```\n"
    )
    replies = [
        {
            "role": "assistant",
            "content": (
                "```yaml\n- tool_name: replace_block\n  args:\n    path: target.py\n"
                '    search_block: "    def f():\\n        return 1"\n'
                '    replacement_block: "    def f():\\n        return 2"\n'
                "    ensure_trailing_newline: false\n```"
            ),
        },
        {"role": "assistant", "content": "Updated target.py to return 2."},
    ]
    outcome = step_bounded(
        max_turns=4,
        offline=True,
        session_text=transcript,
        generate=lambda _m: replies.pop(0),
    )
    assert outcome.stop_reason == "quiescent"
    assert outcome.turns_executed == 4
    assert outcome.error is None
    assert target.read_text(encoding="utf-8") == "    def f():\n        return 2\n"


@pytest.mark.parametrize("max_turns", [None, 1, 2])
def test_bounded_step_pauses_at_typed_grant_denial(tmp_path, monkeypatch, max_turns):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(prefix_matchers={'echo': (lambda argv: False,)})\n"
    )
    transcript = (
        "## TOAS:ASSISTANT\n\n"
        "```yaml\n"
        "- tool_name: echo\n  args: {text: prefix-ran}\n"
        "- tool_name: shell\n  continue_on_error: true\n  args: {argv: [echo, 'denied argument']}\n"
        "- tool_name: echo\n  args: {text: suffix-ran}\n"
        "```\n"
    )

    def unexpected_generation(_messages):
        pytest.fail("the blocked step must not call the model")

    outcome = step_bounded(
        max_turns=max_turns,
        session_text=transcript,
        pause_on_grant_denial=True,
        generate=unexpected_generation,
    )
    expected_denial = {
        "plan_index": 0,
        "operation_index": 1,
        "tool_name": "exec",
        "argv": ["echo", "denied argument"],
        "source": "matcher",
        "prefix": "echo",
        "matcher_index": 0,
    }
    assert outcome.stop_reason == "blocked"
    assert isinstance(outcome.error, StepError)
    assert outcome.error.kind == "grant_denial"
    assert outcome.error.recoverable is False
    assert not outcome.completed
    assert not outcome.quiescent
    assert outcome.turns_executed == 1
    assert outcome.grant_denial == expected_denial
    assert "prefix-ran" in outcome.rendered_text
    assert "suffix-ran" not in outcome.rendered_text
    assert "Retry failed operation" not in outcome.rendered_text
    assert "[BLOCKED] exec:" in outcome.rendered_text
    assert "disallows runtime: echo denied argument" in outcome.error
    journal = workspace / "events.jsonl"
    records = [json.loads(line) for line in journal.read_text().splitlines()]
    request, prefix, denied = [
        record for record in records if record.get("kind") in ("tool_request", "tool_result")
    ]
    assert prefix["payload"]["ok"]
    assert denied["payload"]["outcome"] == "blocked"
    assert denied["payload"]["grant_denial"] == expected_denial
    assert request["payload"][1]["args"]["argv"] == expected_denial["argv"]
    assert len(request["payload"]) == 3
    assert request["metadata"]["execution_id"] == denied["metadata"]["execution_id"]
    assert prefix["metadata"]["execution_id"] == denied["metadata"]["execution_id"]
    assert denied["metadata"]["operation_index"] == 1
    assert not any(record.get("kind") == "llm_call" for record in records)

    decision_id = outcome.command_decision_id
    assert decision_id == denied["metadata"]["execution_id"]
    assert denied["metadata"]["command_decision"] == request["payload"][1]
    before_publish = journal.read_bytes()
    inbox = LocalDecisionInbox(workspace / "inbox")

    # A failed delivery can be retried using only the journal and identity.
    unavailable_inbox_path = workspace / "unavailable"
    unavailable_inbox_path.touch()
    with pytest.raises(OSError):
        publish_command_decision(
            events_path=journal,
            decision_id=decision_id,
            transport=LocalDecisionInbox(unavailable_inbox_path),
        )
    message = publish_command_decision(
        events_path=journal, decision_id=decision_id, transport=inbox
    )
    assert (
        publish_command_decision(events_path=journal, decision_id=decision_id, transport=inbox)
        == message
    )
    assert message == inbox.read(decision_id)
    assert message.choices == ("allow", "deny")
    assert message.source.endswith(f"#{denied['related_to']}/{decision_id}")
    assert "denied argument" in message.what_happened
    assert inbox.poll(decision_id) is None
    assert journal.read_bytes() == before_publish

    # Interactive handling still honors its continue-on-error operation flag.
    interactive = step_bounded(max_turns=1, session_text=transcript)
    assert interactive.stop_reason != "blocked"
    assert interactive.grant_denial is None
    assert "suffix-ran" in interactive.rendered_text


def test_command_decision_publishes_the_working_directory_at_denial(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False)\n"
    )
    original = tmp_path / "original"
    replacement = tmp_path / "replacement"
    original.mkdir()
    replacement.mkdir()
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(original, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("creating directory symlinks requires Windows developer mode or privileges")
    outcome = step_bounded(
        session_text=(
            "## TOAS:ASSISTANT\n\n```yaml\n"
            "- tool_name: shell\n  args: {argv: [echo, probe], cwd: alias}\n```\n"
        ),
        pause_on_grant_denial=True,
    )
    decision_id = outcome.command_decision_id
    assert decision_id is not None
    alias.unlink()
    alias.symlink_to(replacement, target_is_directory=True)

    journal = workspace / "events.jsonl"
    events = [json.loads(line) for line in journal.read_text().splitlines()]
    denial = events[-1]
    assert denial["payload"]["grant_denial_cwd"] == str(original.resolve())
    assert denial["payload"]["grant_denial_executable"]
    assert denial["metadata"]["command_decision"]["args"]["cwd"] == "alias"
    inbox = LocalDecisionInbox(workspace / "inbox")
    message = publish_command_decision(
        events_path=journal, decision_id=decision_id, transport=inbox
    )
    assert json.dumps(str(original.resolve())) in message.what_happened
    assert json.dumps(denial["payload"]["grant_denial_executable"]) in message.what_happened
    assert json.dumps(str(replacement.resolve())) not in message.what_happened
    assert (
        publish_command_decision(events_path=journal, decision_id=decision_id, transport=inbox)
        == message
    )

    del denial["payload"]["grant_denial_cwd"]
    del denial["payload"]["grant_denial_executable"]
    del denial["payload"]["grant_denial_environment"]
    legacy = workspace / "legacy.jsonl"
    _write_events(legacy, [json.dumps(event) for event in events])
    legacy_inbox = LocalDecisionInbox(workspace / "legacy-inbox")
    legacy_message = publish_command_decision(
        events_path=legacy, decision_id=decision_id, transport=legacy_inbox
    )
    assert legacy_message.what_happened == (
        "Assistant shell operation blocked by executable grant policy:\n"
        + json.dumps(denial["metadata"]["command_decision"])
    )
    assert (
        publish_command_decision(
            events_path=legacy, decision_id=decision_id, transport=legacy_inbox
        )
        == legacy_message
    )


def test_grant_denial_at_final_turn_wins_over_turn_limit(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "policy.py").write_text("default = False\nprefix_matchers = {}\n")
    requests = []

    def generate(messages):
        requests.append(messages)
        return {
            "role": "assistant",
            "content": "```yaml\n- tool_name: shell\n  args: {argv: [echo, harmless]}\n```",
        }

    outcome = step_bounded(
        max_turns=2,
        session_text="## TOAS:USER\n\nTry a harmless command.\n",
        pause_on_grant_denial=True,
        generate=generate,
    )
    assert outcome.stop_reason == "blocked"
    assert isinstance(outcome.error, StepError)
    assert outcome.error.kind == "grant_denial"
    assert outcome.error.recoverable is False
    assert outcome.turns_executed == 2
    assert outcome.grant_denial["argv"] == ["echo", "harmless"]
    assert len(requests) == 1


def test_grant_denial_stops_later_executable_fences_without_launching_compound_script(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "policy.py").write_text(
        "default = True\nprefix_matchers = {'pwd': (lambda argv: False,)}\n"
    )
    outcome = step_bounded(
        max_turns=2,
        session_text=(
            "## TOAS:ASSISTANT\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"prefix"}}\n```\n\n'
            "```bash exec\necho harmless > marker.txt\npwd\n```\n\n"
            '```json exec\n{"tool_name":"echo","args":{"text":"suffix"}}\n```\n'
        ),
        pause_on_grant_denial=True,
    )
    assert outcome.stop_reason == "blocked"
    assert isinstance(outcome.error, StepError)
    assert outcome.error.kind == "grant_denial"
    assert outcome.error.recoverable is False
    assert outcome.grant_denial["plan_index"] == 1
    assert outcome.grant_denial["operation_index"] == 0
    assert outcome.grant_denial["argv"] == ["pwd"]
    assert not (tmp_path / "marker.txt").exists()
    assert "[OK] echo: prefix" in outcome.rendered_text
    assert "[BLOCKED] shell_script:" in outcome.rendered_text
    assert "suffix" not in outcome.rendered_text
    records = [json.loads(line) for line in (workspace / "events.jsonl").read_text().splitlines()]
    request, prefix, denied = [
        record for record in records if record.get("kind") in ("tool_request", "tool_result")
    ]
    assert (
        request["payload"]["plans"][1]["requests"][0]["args"]["script"]
        == "echo harmless > marker.txt\npwd"
    )
    assert request["metadata"]["execution_id"] == denied["metadata"]["execution_id"]
    assert prefix["payload"]["ok"]
    assert denied["payload"]["grant_denial"] == outcome.grant_denial
    assert outcome.command_decision_id is None
    inbox = LocalDecisionInbox(workspace / "inbox")
    with pytest.raises(ValueError, match="no recorded command decision"):
        publish_command_decision(
            events_path=workspace / "events.jsonl",
            decision_id=denied["metadata"]["execution_id"],
            transport=inbox,
        )
    assert not inbox.directory.exists()


def test_bounded_step_does_not_pause_on_ordinary_tool_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    outcome = step_bounded(
        max_turns=1,
        session_text=(
            "## TOAS:ASSISTANT\n\n"
            "```yaml\n- tool_name: read_file\n  args: {path: absent.txt}\n```\n"
        ),
        pause_on_grant_denial=True,
    )
    assert outcome.stop_reason != "blocked"
    assert outcome.grant_denial is None
    assert "absent.txt" in outcome.rendered_text


def test_bounded_step_rejects_pause_mode_on_state_transcript(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="requires a conventional transcript"):
        step_bounded(
            session_text="## TOAS:STATE [[alpha]]\n\nstate:\n  goal: a\n",
            pause_on_grant_denial=True,
        )


def test_step_once_threads_semantic_callbacks_to_explicit_step_dep():
    seen = {}

    def fake_run_step(**kwargs):
        seen.update(kwargs)

    answer_cb = lambda _text: None
    reasoning_cb = lambda _text: None
    progress_cb = lambda _obj: None
    projection_cb = lambda _text: None

    step_once(
        stdin_mode=True,
        control="/session show",
        session_path=".toas/session.md",
        on_llm_answer_delta=answer_cb,
        on_llm_reasoning_delta=reasoning_cb,
        on_llm_prompt_progress=progress_cb,
        on_projection_delta=projection_cb,
        run_step_fn=fake_run_step,
    )

    assert seen["stdin_mode"] is True
    assert seen["control"] == "/session show"
    assert seen["session_path"] == ".toas/session.md"
    assert seen["on_llm_answer_delta"] is answer_cb
    assert seen["on_llm_reasoning_delta"] is reasoning_cb
    assert seen["on_llm_prompt_progress"] is progress_cb
    assert seen["on_projection_delta"] is projection_cb


def test_step_once_threads_explicit_stream_policy_to_step_dep():
    seen = {}

    def fake_run_step(**kwargs):
        seen.update(kwargs)

    step_once(
        stream_stdout_enabled=False,
        stream_thinking_enabled=True,
        stream_prompt_progress_enabled=False,
        llm_stream_mode="enabled",
        debug_prompt_progress_enabled=True,
        debug_prompt_progress_file=".toas/progress.log",
        run_step_fn=fake_run_step,
    )

    assert seen["stream_stdout_enabled"] is False
    assert seen["stream_thinking_enabled"] is True
    assert seen["stream_prompt_progress_enabled"] is False
    assert seen["llm_stream_mode"] == "enabled"
    assert seen["debug_prompt_progress_enabled"] is True
    assert seen["debug_prompt_progress_file"] == ".toas/progress.log"


def test_step_outcome_defaults():
    outcome = StepOutcome()
    assert outcome.completed is True
    assert outcome.quiescent is True
    assert outcome.has_executable_content is False
    assert outcome.stop_reason == "quiescent"
    assert outcome.turns_executed == 1
    assert outcome.error is None


def test_step_bounded_defaults_to_single_step():
    calls = []

    def fake_run_step(**kwargs):
        calls.append(kwargs)
        return StepOutcome(completed=True, quiescent=True, turns_executed=1)

    outcome = step_bounded(run_step_fn=fake_run_step)
    assert len(calls) == 1
    assert outcome.completed is True
    assert outcome.turns_executed == 1
    assert outcome.stop_reason == "quiescent"


def test_step_bounded_clamps_nonpositive_max_turns():
    calls = []

    def fake_run_step(**kwargs):
        calls.append(kwargs)
        return StepOutcome(completed=True, quiescent=True, turns_executed=1)

    outcome = step_bounded(max_turns=0, run_step_fn=fake_run_step)
    assert len(calls) == 1
    assert outcome.completed is True
    assert outcome.turns_executed == 1


def test_step_bounded_stops_on_quiescence():
    calls = []

    def fake_run_step(**kwargs):
        calls.append(kwargs)
        return StepOutcome(
            completed=True, quiescent=True, turns_executed=1, stop_reason="quiescent"
        )

    outcome = step_bounded(max_turns=5, run_step_fn=fake_run_step)
    assert len(calls) == 1
    assert outcome.turns_executed == 1
    assert outcome.stop_reason == "quiescent"


def test_step_bounded_chains_until_quiescent():
    turn = 0

    def fake_run_step(**kwargs):
        nonlocal turn
        turn += 1
        if turn < 3:
            return StepOutcome(
                completed=True,
                quiescent=False,
                has_executable_content=True,
                turns_executed=1,
                rendered_text=f"turn {turn}\n",
                transcript=f"transcript {turn}",
            )
        return StepOutcome(
            completed=True,
            quiescent=True,
            has_executable_content=False,
            turns_executed=1,
            rendered_text="final turn\n",
            transcript="final transcript",
        )

    outcome = step_bounded(max_turns=5, run_step_fn=fake_run_step)
    assert turn == 3
    assert outcome.turns_executed == 3
    assert outcome.stop_reason == "quiescent"
    assert outcome.rendered_text == "turn 1\nturn 2\nfinal turn\n"
    assert outcome.transcript == "final transcript"


@pytest.mark.parametrize("max_turns", [1, 2])
def test_step_bounded_halts_on_turn_limit(max_turns):
    turn = 0

    def fake_run_step(**kwargs):
        nonlocal turn
        turn += 1
        return StepOutcome(
            completed=True,
            quiescent=False,
            has_executable_content=True,
            turns_executed=1,
            stop_reason=None,
        )

    outcome = step_bounded(max_turns=max_turns, run_step_fn=fake_run_step)
    assert turn == max_turns
    assert outcome.turns_executed == max_turns
    assert outcome.stop_reason == "turn_limit"


def test_step_bounded_halts_on_error():
    turn = 0

    def fake_run_step(**kwargs):
        nonlocal turn
        turn += 1
        return StepOutcome(
            completed=False,
            quiescent=False,
            error="tool boom",
            stop_reason="error",
            turns_executed=1,
        )

    outcome = step_bounded(max_turns=5, run_step_fn=fake_run_step)
    assert turn == 1
    assert outcome.completed is False
    assert outcome.stop_reason == "error"
    assert outcome.error == "tool boom"
    assert outcome.turns_executed == 1


def test_step_bounded_halts_on_cancellation():
    calls = []

    def fake_run_step(**kwargs):
        calls.append(kwargs)
        return StepOutcome(completed=True, quiescent=False, turns_executed=1)

    outcome = step_bounded(max_turns=5, is_cancelled=lambda: True, run_step_fn=fake_run_step)
    assert len(calls) == 0
    assert outcome.stop_reason == "interrupted"
    assert outcome.turns_executed == 0


def test_step_run_options_validates_kwargs_and_forwards_non_defaults():
    from toas.runtime.step_options import (
        PreviewOptions,
        StepRunOptions,
        StepTargetOptions,
        StreamCallbacks,
        StreamOptions,
    )

    assert StepRunOptions().to_run_step_kwargs() == {}

    with pytest.raises(TypeError, match="unexpected keyword argument 'bogus_flag'"):
        step_once(bogus_flag=True, run_step_fn=lambda **_k: None)

    with pytest.raises(TypeError, match="unexpected keyword argument 'command_error_feedback'"):
        step_bounded(command_error_feedback="offline", run_step_fn=lambda **_k: None)

    with pytest.raises(TypeError, match="unexpected keyword argument 'generate'"):
        StepRunOptions.from_kwargs({"generate": lambda _m: {}}, generate_key="generate_override")

    gen = lambda _m: {"role": "assistant", "content": "ok"}
    marker_cb = lambda _m: None
    base = StepRunOptions(
        target=StepTargetOptions(session_path="a.md", infer_from="STATE/1"),
        preview=PreviewOptions(preview=True),
        callbacks=StreamCallbacks(on_marker_decorations=marker_cb),
        stream=StreamOptions(stream_stdout_enabled=False),
        generate=gen,
        offline=True,
    )
    merged = StepRunOptions.from_kwargs(
        {"session_path": "b.md", "preview_response": True},
        base=base,
    )
    assert merged.target.session_path == "b.md"
    assert merged.target.infer_from == "STATE/1"
    assert merged.preview.preview is True
    assert merged.preview.preview_response is True

    seen: dict = {}
    outcome = step_once(options=merged, run_step_fn=lambda **kw: seen.update(kw))
    assert outcome == StepOutcome(completed=True)
    assert seen == {
        "session_path": "b.md",
        "infer_from": "STATE/1",
        "preview": True,
        "preview_response": True,
        "on_marker_decorations": marker_cb,
        "stream_stdout_enabled": False,
        "generate_override": gen,
        "offline": True,
    }


def test_heads_lines_formats_selected_head(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"hi","metadata":{}}',
            '{"id":"n2","parent":"n1","role":"assistant","content":"selected","metadata":{},"head":{"selected":true}}',
            '{"id":"h0","type":"head","name":"main","parent":"n2","selected":true}',
        ],
    )

    out = heads_lines(events_path=events_path)

    assert out.lines[0] == "heads: selected history graph leaf set (1 head(s))"
    assert out.lines[1] == (
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history"
    )
    assert any("n2 assistant: selected" in line for line in out.lines)


def test_heads_lines_computes_stats_without_per_head_lineage(tmp_path, monkeypatch):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"root","provenance":{"source":"user_authored"}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"main","provenance":{"source":"llm_generated"}}',
            '{"id":"n2","parent":"n1","role":"assistant","content":"same role","provenance":{"source":"llm_generated"}}',
            '{"id":"n3","parent":"n1","role":"user","content":"branch","provenance":{"source":"user_authored"}}',
        ],
    )

    def fail_message_lineage(*_args, **_kwargs):
        raise AssertionError("heads_lines should not rebuild each head lineage")

    monkeypatch.setattr("toas.operator_api.message_lineage", fail_message_lineage)

    out = heads_lines(events_path=events_path)

    assert out.lines == [
        "heads: selected history graph leaf set (2 head(s))",
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history",
        "  n2 assistant: same role  [d=3 t=1 G:2 U:1]",
        "  n3 user: branch  [d=3 t=2 G:1 U:2]",
    ]


def test_heads_lines_defaults_to_hot_leaf_set_when_segments_exist(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"cold root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"hot root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = heads_lines(events_path=events_path)

    assert out.lines == [
        "heads: selected history graph leaf set (1 head(s))",
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history",
        "  n2 assistant: hot head  [d=2 t=1 ?:2]",
    ]


def test_heads_lines_sources_select_physical_leaf_set_with_qualified_ids(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"cold root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"hot root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = heads_lines(events_path=events_path, source_tokens=["segments", "hot"])

    assert out.lines == [
        "heads: selected history graph leaf set (2 head(s))",
        "scope: compact branch-tip view across selected sources: segments hot",
        "  000001:n2 assistant: cold head  [d=2 t=1 ?:2]",
        "  hot:n2 assistant: hot head  [d=2 t=1 ?:2]",
    ]


def test_lineage_stats_counts_turns_and_unknown_provenance():
    assert operator_api_mod._lineage_stats(
        [
            {"role": "user", "content": "root", "provenance": {"source": "user_authored"}},
            {"role": "assistant", "content": "reply"},
            {"role": "assistant", "content": "followup", "provenance": {"source": "llm_generated"}},
        ]
    ) == {
        "depth": 3,
        "turns": 1,
        "provenance": {"user_authored": 1, "?": 1, "llm_generated": 1},
    }


def test_lineage_stats_empty_lineage_returns_zeroes():
    assert operator_api_mod._lineage_stats([]) == {"depth": 0, "turns": 0, "provenance": {}}


def test_history_lines_returns_root_to_head_lineage_window(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"hi","metadata":{}}',
            '{"id":"n2","parent":"n1","role":"assistant","content":"selected","metadata":{},"head":{"selected":true}}',
            '{"id":"h0","type":"head","name":"main","parent":"n2","selected":true}',
            '{"id":"b0","type":"bind","name":"default","parent":"n2","selected":true}',
        ],
    )

    out = history_lines(events_path=events_path, limit=3)

    assert out.lines == [
        "history: root-to-head lineage (n2)",
        "- n0 user: hello",
        "- n1 assistant: hi",
        "- n2 assistant: selected",
    ]


def test_history_lines_omits_earlier_lineage_rows_when_limit_is_smaller(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"root","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"one","metadata":{}}',
            '{"id":"n2","parent":"n1","role":"user","content":"two","metadata":{}}',
            '{"id":"n3","parent":"n2","role":"assistant","content":"three","metadata":{}}',
        ],
    )

    out = history_lines(events_path=events_path, limit=2)

    assert out.lines == [
        "history: root-to-head lineage (n3)",
        "... 2 earlier lineage event(s) omitted",
        "- n2 user: two",
        "- n3 assistant: three",
    ]


def test_history_lines_with_sources_uses_hot_head_as_default_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold root","metadata":{}}\n',
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, limit=5, source_tokens=["segments", "hot"])

    assert out.lines == [
        "history: root-to-head lineage (hot:n2)",
        "- hot:n1 user: hot root",
        "- hot:n2 assistant: hot head",
    ]


def test_history_lines_with_single_hot_source_keeps_local_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, limit=5, source_tokens=["hot"])

    assert out.lines == [
        "history: root-to-head lineage (n2)",
        "- n1 user: hot root",
        "- n2 assistant: hot head",
    ]


def test_history_lines_with_single_non_hot_source_defaults_to_local_head(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    other_path = tmp_path / "other.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text("", encoding="utf-8")
    other_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"other root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"other head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, source_tokens=[str(other_path)])

    assert out.lines == [
        "history: root-to-head lineage (n2)",
        "- n1 user: other root",
        "- n2 assistant: other head",
    ]


def test_history_lines_with_segments_only_defaults_to_latest_selected_source_head(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    events_path.write_text("", encoding="utf-8")
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"old root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"old head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    (segments_dir / "000002-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"new root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"new head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, source_tokens=["segments"])

    assert out.lines == [
        "history: root-to-head lineage (000002:n2)",
        "- 000002:n1 user: new root",
        "- 000002:n2 assistant: new head",
    ]


def test_history_lines_with_single_source_accepts_explicit_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot head","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, head_id="n1", source_tokens=["hot"])

    assert out.lines == [
        "history: root-to-head lineage (n1)",
        "- n1 user: hot root",
    ]


def test_history_lines_with_single_source_accepts_matching_qualified_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, head_id="hot:n1", source_tokens=["hot"])

    assert out.lines == [
        "history: root-to-head lineage (n1)",
        "- n1 user: hot root",
    ]


def test_history_lines_with_single_source_refuses_missing_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="projection anchor not found: n9"):
        history_lines(events_path=events_path, head_id="n9", source_tokens=["hot"])


def test_history_lines_with_single_source_refuses_wrong_qualified_source(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="projection anchor source not selected: other"):
        history_lines(events_path=events_path, head_id="other:n1", source_tokens=["hot"])


def test_history_lines_with_sources_accepts_qualified_anchor_after_divergence(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"follow","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(
        events_path=events_path, head_id="hot:n3", source_tokens=["segments", "hot"]
    )

    assert out.lines == [
        "history: root-to-head lineage (hot:n3)",
        "- hot:n1 user: root",
        "- hot:n2 assistant: hot",
        "- hot:n3 user: follow",
    ]


def test_history_lines_with_sources_accepts_unique_bare_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold root","metadata":{}}\n',
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n2","parent":null,"role":"assistant","content":"hot only","metadata":{}}\n',
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, head_id="n2", source_tokens=["segments", "hot"])

    assert out.lines == [
        "history: root-to-head lineage (hot:n2)",
        "- hot:n2 assistant: hot only",
    ]


def test_history_lines_with_sources_refuses_ambiguous_bare_anchor_after_divergence(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="ambiguous across selected sources"):
        history_lines(events_path=events_path, head_id="n2", source_tokens=["segments", "hot"])


def test_history_lines_with_sources_refuses_unselected_qualified_anchor_source(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    other_path = tmp_path / "other.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )
    other_path.write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="projection anchor source not selected: missing"):
        history_lines(
            events_path=events_path, head_id="missing:n1", source_tokens=[str(other_path), "hot"]
        )


def test_history_lines_with_sources_refuses_missing_qualified_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    other_path = tmp_path / "other.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )
    other_path.write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="projection anchor not found: hot:n9"):
        history_lines(
            events_path=events_path, head_id="hot:n9", source_tokens=[str(other_path), "hot"]
        )


def test_history_lines_with_sources_refuses_missing_bare_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    other_path = tmp_path / "other.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )
    other_path.write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="projection anchor not found: n9"):
        history_lines(events_path=events_path, head_id="n9", source_tokens=[str(other_path), "hot"])


def test_history_lines_with_sources_treats_invalid_qualified_shape_as_bare_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    other_path = tmp_path / "other.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot root","metadata":{}}\n',
        encoding="utf-8",
    )
    other_path.write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="projection anchor not found: :n1"):
        history_lines(
            events_path=events_path, head_id=":n1", source_tokens=[str(other_path), "hot"]
        )


def test_history_lines_with_sources_resolves_stitched_common_prefix_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"same","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"same","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"diverged","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = history_lines(
        events_path=events_path, head_id="hot:n2", source_tokens=["segments", "hot"]
    )

    assert out.lines == [
        "history: root-to-head lineage (000001:n2)",
        "- 000001:n1 user: root",
        "- 000001:n2 assistant: same",
    ]


def test_history_lines_with_sources_defaults_to_last_selected_head_when_hot_absent(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    older_path = tmp_path / "older.jsonl"
    newer_path = tmp_path / "newer.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text("", encoding="utf-8")
    older_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"older","metadata":{}}\n',
        encoding="utf-8",
    )
    newer_path.write_text(
        '{"id":"n1","parent":null,"role":"assistant","content":"newer","metadata":{}}\n',
        encoding="utf-8",
    )

    out = history_lines(events_path=events_path, source_tokens=[str(older_path), str(newer_path)])

    assert out.lines == [
        f"history: root-to-head lineage ({newer_path.resolve()}:n1)",
        f"- {newer_path.resolve()}:n1 assistant: newer",
    ]


def test_history_lines_with_sources_refuses_when_no_selected_head_exists(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text("", encoding="utf-8")

    with pytest.raises(SystemExit, match="could not select a default head"):
        history_lines(events_path=events_path, source_tokens=["hot"])


def test_transcript_text_projects_selected_head(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"hi","metadata":{}}',
            '{"id":"h0","type":"head","name":"main","parent":"n1","selected":true}',
        ],
    )
    out = transcript_text(events_path=events_path)
    assert "## TOAS:USER" in out.text
    assert "hello" in out.text


def test_transcript_text_with_sources_projects_qualified_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = transcript_text(
        events_path=events_path, head_id="hot:n2", source_tokens=["segments", "hot"]
    )

    assert "root" in out.text
    assert "hot" in out.text
    assert "cold" not in out.text


def test_transcript_text_projects_state_geometry_and_records_selection(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"state","content":"state:\\n  goal: a","metadata":{"marker":"## TOAS:STATE [[alpha]] [key:true]"}}',
            '{"id":"n1","parent":"n0","role":"state","content":"state:\\n  goal: b","metadata":{"marker":"## TOAS:STATE [[bravo]]"}}',
            '{"id":"h0","type":"head","name":"main","parent":"n1","selected":true}',
        ],
    )
    # Default is pure snapshots
    out_default = transcript_text(events_path=events_path)
    assert "## TOAS:STATE [[alpha]] [key:true]" in out_default.text
    assert "## TOAS:STATE [[bravo]]" in out_default.text
    assert "STATE-DIFF" not in out_default.text

    # Redundant alias with record=True
    out_redundant = transcript_text(events_path=events_path, projection="redundant", record=True)
    assert "## TOAS:STATE-DIFF [[alpha->bravo]]" in out_redundant.text

    # Subsequent call reuses durably recorded selection
    out_recorded = transcript_text(events_path=events_path)
    assert "## TOAS:STATE-DIFF [[alpha->bravo]]" in out_recorded.text

    # Total Run Delta
    out_delta = transcript_text(events_path=events_path, snapshots="anchor", diffs="cumulative")
    assert "## TOAS:STATE-DIFF [[alpha->bravo]]" in out_delta.text
    assert "## TOAS:STATE [[bravo]]" not in out_delta.text


def test_llm_input_messages_projects_selected_head(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"hi","metadata":{}}',
            '{"id":"h0","type":"head","name":"main","parent":"n1","selected":true}',
        ],
    )
    out = llm_input_messages(events_path=events_path)
    assert out.messages[0]["role"] == "user"


def test_llm_input_messages_with_sources_projects_qualified_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"cold","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"hot","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = llm_input_messages(
        events_path=events_path, head_id="hot:n2", source_tokens=["segments", "hot"]
    )

    assert out.messages == [
        {"role": "user", "content": "root"},
        {"role": "assistant", "content": "hot"},
    ]


def test_llm_input_envelope_with_sources_uses_selected_anchor(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n1","parent":null,"role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    out = llm_input_messages(
        events_path=events_path, head_id="hot:n1", source_tokens=["segments", "hot"], envelope=True
    )

    rendered = "\n".join(message["content"] for message in out.messages)
    assert "hot" in rendered
    assert "cold" not in rendered


def test_llm_input_envelope_prepends_packet_system_message(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"hi","metadata":{}}',
            '{"kind":"lens_artifact","payload":{"action":"set","title":"Goal",'
            '"distillation":"keep it bounded","use_when":"always",'
            '"source_pointers":["n0"]}}',
            '{"id":"h0","type":"head","name":"main","parent":"n1","selected":true}',
        ],
    )

    core = llm_input_messages(events_path=events_path)
    envelope = llm_input_messages(events_path=events_path, envelope=True)

    # Core projection is unchanged: no synthetic packet/system message.
    assert all(message["role"] != "system" for message in core.messages)
    # Envelope view prepends exactly the packet system message above the body.
    assert envelope.messages[0]["role"] == "system"
    assert "Context Assembly Packet" in envelope.messages[0]["content"]
    assert envelope.messages[1:] == core.messages


def test_llm_input_envelope_without_artifacts_matches_core(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"hi","metadata":{}}',
            '{"id":"h0","type":"head","name":"main","parent":"n1","selected":true}',
        ],
    )

    core = llm_input_messages(events_path=events_path)
    envelope = llm_input_messages(events_path=events_path, envelope=True)
    assert envelope.messages == core.messages


@pytest.mark.parametrize("journal_path", [".toas/events.jsonl", "events.jsonl"])
def test_llm_input_envelope_uses_target_workspace(tmp_path, monkeypatch, journal_path):
    caller = tmp_path / "caller"
    target = tmp_path / "target"
    caller.mkdir()
    target.mkdir()
    monkeypatch.chdir(caller)
    (caller / "toas.toml").write_text('[llm]\ntarget = "unavailable"\n', encoding="utf-8")
    (target / "toas.toml").write_text(
        '[session]\nmodel_turn_ids = "short"\ntranscript_path = "draft.md"\n',
        encoding="utf-8",
    )
    (caller / ".toas").mkdir()
    (caller / ".toas/session.md").write_text(
        "## TOAS:CHANNEL sidebar\nforeign draft\n", encoding="utf-8"
    )
    events_path = target / journal_path
    events_path.parent.mkdir(exist_ok=True)
    journal = b'{"id":"m_abcdef123456","parent":null,"role":"user","content":"target history","metadata":{}}\n'
    events_path.write_bytes(journal)
    draft = target / "draft.md"
    draft_text = "## TOAS:CHANNEL sidebar\ntarget draft\n"

    # With no target active channel, only the target workspace controls the journal view.
    projected = llm_input_messages(events_path=events_path, envelope=True)
    assert projected.messages == [{"role": "user", "content": "[m_a*bcdef1]\ntarget history"}]
    assert (
        llm_input_messages(events_path=events_path, envelope=True, inspect_active_channel=True)
        == projected
    )
    core = llm_input_messages(events_path=events_path, inspect_active_channel=True)
    assert core.messages == [{"role": "user", "content": "target history"}]

    draft.write_text(draft_text, encoding="utf-8")
    active = llm_input_messages(events_path=events_path, envelope=True, inspect_active_channel=True)
    assert active.messages == [{"role": "user", "content": "target draft"}]
    assert draft.read_text(encoding="utf-8") == draft_text
    assert events_path.read_bytes() == journal


def test_query_surfaces_keep_independent_hot_history_local_without_lcp_stitching(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"assistant","content":"from cold","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n2","parent":null,"role":"user","content":"from hot","metadata":{}}\n',
        encoding="utf-8",
    )

    heads = heads_lines(events_path=events_path)
    history = history_lines(events_path=events_path, limit=5)
    transcript = transcript_text(events_path=events_path)
    llm_input = llm_input_messages(events_path=events_path)

    assert any("n2 user: from hot" in line for line in heads.lines)
    assert not any("from cold" in line for line in heads.lines)
    assert not any("from cold" in line for line in history.lines)
    assert "from cold" not in transcript.text
    assert "from hot" in transcript.text
    assert [message["content"] for message in llm_input.messages] == ["from hot"]


def test_graph_text_defaults_to_hot_source_without_segments(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"assistant","content":"from cold","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n2","parent":null,"role":"user","content":"from hot","metadata":{}}\n',
        encoding="utf-8",
    )

    out = graph_text(events_path=events_path)

    assert "graph: selected history graph (temporal projection)" in out.text
    assert "n0 u hello" not in out.text
    assert "n1 a from cold" not in out.text
    assert "n2 u from hot" in out.text


def test_graph_text_sources_can_opt_into_segments_and_hot(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        '{"id":"n0","parent":null,"role":"user","content":"from segment","metadata":{}}\n',
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"from hot","metadata":{}}\n',
        encoding="utf-8",
    )

    out = graph_text(events_path=events_path, source_tokens=["segments", "hot"])

    assert "scope: topology view across selected sources: segments hot" in out.text
    assert "000001:n0 u from segment" in out.text
    assert "hot:n1 u from hot" in out.text


def test_graph_text_sources_show_qualified_ids_without_stitch_diagnostics(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"shared reply","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"cold branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"shared reply","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"hot branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = graph_text(events_path=events_path, source_tokens=["segments", "hot"])

    assert "stitch:" not in out.text
    assert "000001:n1 u shared root" in out.text
    assert "hot:n1 u shared root" in out.text
    assert "000001:n3 u cold branch" in out.text
    assert "hot:n3 u hot branch" in out.text

    diagnostic_out = graph_text(
        events_path=events_path,
        source_tokens=["segments", "hot"],
        stitch_diagnostics=True,
    )

    assert "stitch-diagnostics: common prefix 2 node(s)" in diagnostic_out.text
    assert "stitch-diagnostics: 000001:n1 == hot:n1" in diagnostic_out.text
    assert "stitch-diagnostics: 000001:n2 == hot:n2" in diagnostic_out.text


def test_graph_text_renders_local_neighborhood(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        (
            '{"id":"n0","parent":null,"role":"user","content":"root","metadata":{}}\n'
            '{"id":"n1","parent":"n0","role":"assistant","content":"anchor parent","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"user","content":"anchor","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"assistant","content":"first child","metadata":{}}\n'
            '{"id":"n4","parent":"n3","role":"user","content":"grandchild","metadata":{}}\n'
            '{"id":"n5","parent":"n1","role":"user","content":"sibling","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = graph_text(events_path=events_path, anchor_id="n2")

    assert "neighborhood: anchor n2 (-1 +1)" in out.text
    assert "n0 u root" not in out.text
    assert "n1 a anchor parent" in out.text
    assert "n2 u anchor" in out.text
    assert "n3 a first child" in out.text
    assert "n4 u grandchild" not in out.text
    assert "n5 u sibling" not in out.text


def test_graph_text_renders_anchor_only_neighborhood(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        (
            '{"id":"n1","parent":null,"role":"user","content":"parent","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"anchor","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"child","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = graph_text(events_path=events_path, anchor_id="n2", before=0, after=0)

    assert "neighborhood: anchor n2 (-0 +0)" in out.text
    assert "n1 u parent" not in out.text
    assert "n2 a anchor" in out.text
    assert "n3 u child" not in out.text


def test_graph_text_selected_source_neighborhood_resolves_stitched_aliases(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"shared reply","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"cold branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"n1","parent":"n0","role":"user","content":"shared root","metadata":{}}\n'
            '{"id":"n2","parent":"n1","role":"assistant","content":"shared reply","metadata":{}}\n'
            '{"id":"n3","parent":"n2","role":"user","content":"hot branch","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = graph_text(
        events_path=events_path,
        source_tokens=["segments", "hot"],
        anchor_id="n2",
        before=0,
        after=0,
    )

    assert "neighborhood: anchor n2 (-0 +0)" in out.text
    assert "aliases: 000001:n2 == hot:n2" in out.text
    assert "000001:n1 u shared root" not in out.text
    assert "hot:n1 u shared root" not in out.text
    assert "000001:n2 a shared reply" in out.text
    assert "hot:n2 a shared reply" in out.text
    assert "000001:n3 u cold branch" not in out.text
    assert "hot:n3 u hot branch" not in out.text


def test_graph_text_selected_source_neighborhood_resolves_qualified_stitched_alias(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True, exist_ok=True)
    (segments_dir / "000001-events.jsonl").write_text(
        (
            '{"id":"c1","parent":"n0","role":"user","content":"root","metadata":{}}\n'
            '{"id":"c2","parent":"c1","role":"assistant","content":"reply","metadata":{}}\n'
        ),
        encoding="utf-8",
    )
    events_path.write_text(
        (
            '{"id":"h1","parent":"n0","role":"user","content":"root","metadata":{}}\n'
            '{"id":"h2","parent":"h1","role":"assistant","content":"reply","metadata":{}}\n'
        ),
        encoding="utf-8",
    )

    out = graph_text(
        events_path=events_path,
        source_tokens=["segments", "hot"],
        anchor_id="hot:h2",
        before=0,
        after=0,
    )

    assert "aliases: 000001:c2 == hot:h2" in out.text
    assert "000001:c2 a reply" in out.text
    assert "hot:h2 a reply" in out.text


def test_graph_text_neighborhood_requires_existing_anchor(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"only","metadata":{}}\n',
        encoding="utf-8",
    )

    with pytest.raises(SystemExit, match="graph neighborhood anchor not found: missing"):
        graph_text(events_path=events_path, anchor_id="missing")


def test_transcript_and_llm_input_default_hot_when_same_local_ids_exist_across_sources(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_cross_source_same_local_id_history(events_path)

    transcript = transcript_text(events_path=events_path)
    llm_input = llm_input_messages(events_path=events_path)

    assert "hot root" in transcript.text
    assert "cold root" not in transcript.text
    assert llm_input.messages == [{"role": "user", "content": "hot root"}]


def test_heads_lines_defaults_hot_when_same_local_ids_exist_across_sources(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_cross_source_same_local_id_history(events_path)

    out = heads_lines(events_path=events_path)

    assert out.lines == [
        "heads: selected history graph leaf set (1 head(s))",
        "scope: compact branch-tip view across hot history; use `--sources` to select broader history",
        "  n1 user: hot root  [d=1 t=0 ?:1]",
    ]


def test_history_lines_defaults_hot_when_same_local_ids_exist_across_sources(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_cross_source_same_local_id_history(events_path)

    out = history_lines(events_path=events_path, limit=5)

    assert out.lines == [
        "history: root-to-head lineage (n1)",
        "- n1 user: hot root",
    ]


def test_graph_text_refuses_ambiguous_same_local_ids_across_sources(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_cross_source_same_local_id_history(events_path)

    out = graph_text(events_path=events_path)

    assert "hot root" in out.text
    assert "cold root" not in out.text


@pytest.mark.parametrize(
    ("surface_fn", "kwargs"),
    [
        (heads_lines, {}),
        (history_lines, {"limit": 5}),
        (transcript_text, {}),
        (llm_input_messages, {}),
    ],
)
def test_history_query_surfaces_refuse_fatal_history_corruption(tmp_path, surface_fn, kwargs):
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_duplicate_id_history(events_path)

    with pytest.raises(SystemExit, match="fatal durable-history corruption: duplicate_message_id"):
        surface_fn(events_path=events_path, **kwargs)


def test_graph_text_refuses_fatal_history_corruption(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_duplicate_id_history(events_path)

    with pytest.raises(SystemExit, match="fatal durable-history corruption: duplicate_message_id"):
        graph_text(events_path=events_path)


def test_transcript_text_refuses_fatal_history_corruption(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    _write_duplicate_id_history(events_path)

    with pytest.raises(SystemExit, match="fatal durable-history corruption: duplicate_message_id"):
        transcript_text(events_path=events_path)


@pytest.mark.parametrize("declaration", [None, "Shell policy: add uname"])
def test_prompt_text_resolves_with_configured_constraints(tmp_path, monkeypatch, declaration):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "toas.toml").write_text(
        '[prompt]\nconstraints = ["tools-guidance-core"]\n[shell]\nallowed_commands = ["pwd"]\n',
        encoding="utf-8",
    )
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    messages = [{"id": "n0", "parent": None, "role": "user", "content": "hello", "metadata": {}}]
    if declaration:
        messages.append(
            {"id": "n1", "parent": "n0", "role": "control", "content": declaration, "metadata": {}}
        )
    _write_events(events_path, [json.dumps(message) for message in messages])
    out = prompt_text(events_path=events_path, ref="default")
    expected = "pwd, uname" if declaration else "pwd"
    assert re.findall(r"allowed commands \(shell\.allowed_commands\): ([^\n]+)", out.text) == [
        expected,
        expected,
    ]


def test_prompt_list_lines_lists_assets():
    out = prompt_list_lines()
    assert any(line.startswith("session-start") for line in out.lines)


def test_session_path_text_uses_resolved_config_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "toas.toml").write_text(
        '[session]\ntranscript_path = ".toas/session-purpose.md"\n', encoding="utf-8"
    )
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path, ['{"id":"n0","parent":null,"role":"user","content":"hello","metadata":{}}']
    )
    out = session_path_text(events_path=events_path)
    assert out.path == ".toas/session-purpose.md"


def test_session_path_text_prefers_selected_surface_binding_over_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    events_path.write_text(
        (
            '{"kind": "config_override", "payload": {"session": {"transcript_path": ".toas/from-config.md"}}}\n'
            '{"kind": "surface_bind", "payload": {"surface_id": "docs", "transcript_path": ".toas/from-surface.md"}}\n'
            '{"kind": "surface_select", "payload": {"surface_id": "docs"}}\n'
        ),
        encoding="utf-8",
    )
    out = session_path_text(events_path=events_path)
    assert out.path == ".toas/from-surface.md"


def test_surface_lines_bind_and_select_roundtrip(tmp_path):
    events_path = tmp_path / ".toas" / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    out_empty = surface_lines(events_path=events_path)
    assert out_empty.lines == ["surfaces: (none)"]

    bound = bind_surface(
        events_path=events_path,
        surface_id="docs",
        transcript_path=".toas/session-docs.md",
        reason="seed",
    )
    assert bound.message == "bound surface docs -> .toas/session-docs.md"
    selected = select_surface(events_path=events_path, surface_id="docs")
    assert selected.message == "selected surface docs"

    out = surface_lines(events_path=events_path)
    assert out.lines == ["surfaces:", "* docs\t.toas/session-docs.md"]


def test_diff_lines_reports_common_ancestor(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"root","metadata":{}}',
            '{"id":"a","parent":"n0","role":"assistant","content":"left","metadata":{}}',
            '{"id":"b","parent":"n0","role":"assistant","content":"right","metadata":{}}',
        ],
    )
    out = diff_lines(events_path=events_path, head_a="a", head_b="b")
    assert any("common ancestor: n0" in line for line in out.lines)


def test_ancestry_lines_reports_tail(tmp_path):
    events_path = tmp_path / ".toas/events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)
    _write_events(
        events_path,
        [
            '{"id":"n0","parent":null,"role":"user","content":"u0","metadata":{}}',
            '{"id":"n1","parent":"n0","role":"assistant","content":"a1","metadata":{}}',
            '{"id":"n2","parent":"n1","role":"user","content":"u2","metadata":{}}',
        ],
    )
    out = ancestry_lines(events_path=events_path, message_id="n2", depth=2)
    assert len(out.lines) == 2


def test_rebind_surface_writes_records(tmp_path, monkeypatch):
    from toas.operator_api import rebind_surface

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    outcome = rebind_surface(
        events_path=events_path,
        surface_id="s1",
        from_head_id="h1",
        to_head_id="h2",
        reason="test",
    )

    assert "rebound surface s1 from h1 to h2" in outcome.message
    text = events_path.read_text(encoding="utf-8")
    assert '"kind": "surface_rebind"' in text
    assert '"kind": "surface_guardrail"' in text


def test_index_rebuild_message(tmp_path, monkeypatch):
    from toas.operator_api import index_rebuild_message

    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"id": "n1", "parent": null, "role": "user", "content": "hello"}\n',
        encoding="utf-8",
    )

    outcome = index_rebuild_message(events_path=events_path)

    assert "1 message event(s) indexed" in outcome.message
    assert (tmp_path / "events.idx").exists()


def test_index_rebuild_message_rebuilds_segmented_logical_indexes(tmp_path):
    from toas.operator_api import index_rebuild_message

    events_path = tmp_path / ".toas" / "events.jsonl"
    segments_dir = events_path.parent / "segments"
    segments_dir.mkdir(parents=True)
    segment_path = segments_dir / "000001-events.jsonl"
    segment_path.write_text(
        '{"id":"n1","parent":"n0","role":"user","content":"cold","metadata":{}}\n',
        encoding="utf-8",
    )
    events_path.write_text(
        '{"id":"n2","parent":"n1","role":"assistant","content":"hot","metadata":{}}\n',
        encoding="utf-8",
    )

    outcome = index_rebuild_message(events_path=events_path)

    assert "2 index files" in outcome.message
    assert "2 message event(s) indexed" in outcome.message
    assert (segments_dir / "000001-events.idx").exists()
    assert (events_path.parent / "events.idx").exists()


def test_prov_summary_includes_unknown(tmp_path, monkeypatch):
    from toas.operator_api import _prov_summary

    assert _prov_summary({"?": 3}) == "?:3"
    assert _prov_summary({"llm_generated": 1, "?": 2}) == "G:1 ?:2"


def test_graph_text_handles_consequence_projection(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"id": "n1", "parent": null, "role": "user", "content": "hello"}\n',
        encoding="utf-8",
    )

    out = graph_text(events_path=events_path, projection="consequence")

    assert "graph: selected history graph (consequence projection)" in out.text
    assert "n1" in out.text


def test_graph_text_marks_empty_graph_explicitly(tmp_path):
    from toas.operator_api import graph_text

    events_path = tmp_path / "events.jsonl"
    events_path.write_text("", encoding="utf-8")

    out = graph_text(events_path=events_path)

    assert "graph: selected history graph (temporal projection)" in out.text
    assert "(empty)" in out.text


def test_graph_text_refuses_oversized_full_render(tmp_path):
    from toas.operator_api import _GRAPH_FULL_RENDER_NODE_LIMIT, graph_text

    events_path = tmp_path / "events.jsonl"
    _write_events(
        events_path,
        [
            f'{{"id":"n{index}","parent":{"null" if index == 0 else json.dumps(f"n{index - 1}")},"role":"user","content":"x","metadata":{{}}}}'
            for index in range(_GRAPH_FULL_RENDER_NODE_LIMIT + 1)
        ],
    )

    out = graph_text(events_path=events_path)

    assert "graph render refused" in out.text
    assert str(_GRAPH_FULL_RENDER_NODE_LIMIT + 1) in out.text
    assert "`toas history` for one bounded lineage through this graph" in out.text


def _write_graph_neighbor_fixture(tmp_path):
    events_path = tmp_path / "events.jsonl"
    events_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"hello"}\n',
        encoding="utf-8",
    )

    other_path = tmp_path / "other.jsonl"
    other_path.write_text(
        '{"id":"n1","parent":null,"role":"user","content":"other"}\n', encoding="utf-8"
    )
    return events_path, other_path


def test_graph_neighborhood_anchor_falls_back_when_stitch_unavailable(tmp_path, monkeypatch):
    from toas.graph_stitch_edges import SelectedScopeLcpStitch
    from toas.operator_api import graph_text

    events_path, other_path = _write_graph_neighbor_fixture(tmp_path)

    monkeypatch.setattr(
        "toas.operator_api.selected_scope_lcp_stitch",
        lambda _histories: SelectedScopeLcpStitch(required=True, nodes=(), reason="mocked_reason"),
    )
    out = graph_text(
        events_path=events_path,
        source_tokens=["hot", str(other_path)],
        anchor_id="hot:n1",
        before=1,
        after=1,
    )
    assert "hot:n1" in out.text


def test_graph_neighborhood_anchor_falls_back_when_stitch_has_no_match(tmp_path, monkeypatch):
    from toas.graph_stitch_edges import SelectedScopeLcpStitch, StitchedScopeNode
    from toas.operator_api import graph_text

    events_path, other_path = _write_graph_neighbor_fixture(tmp_path)

    monkeypatch.setattr(
        "toas.operator_api.selected_scope_lcp_stitch",
        lambda _histories: SelectedScopeLcpStitch(
            required=True,
            nodes=(
                StitchedScopeNode(
                    canonical=("hot", "n2"),
                    pseudonyms=(("hot", "n2"), ("other", "n2")),
                ),
            ),
            reason=None,
        ),
    )
    out = graph_text(
        events_path=events_path,
        source_tokens=["hot", str(other_path)],
        anchor_id="hot:n1",
        before=1,
        after=1,
    )
    assert "hot:n1" in out.text


def test_graph_neighborhood_anchor_refuses_ambiguous_stitched_alias(tmp_path, monkeypatch):
    from toas.graph_stitch_edges import SelectedScopeLcpStitch, StitchedScopeNode
    from toas.operator_api import graph_text

    events_path, other_path = _write_graph_neighbor_fixture(tmp_path)

    monkeypatch.setattr(
        "toas.operator_api.selected_scope_lcp_stitch",
        lambda _histories: SelectedScopeLcpStitch(
            required=True,
            nodes=(
                StitchedScopeNode(
                    canonical=("hot", "n1"),
                    pseudonyms=(("hot", "n1"), ("other", "n1")),
                ),
                StitchedScopeNode(
                    canonical=("hot", "n1"),
                    pseudonyms=(("hot", "n1"), ("other", "n2")),
                ),
            ),
            reason=None,
        ),
    )
    with pytest.raises(
        SystemExit, match="graph neighborhood anchor is ambiguous across stitched aliases"
    ):
        graph_text(
            events_path=events_path,
            source_tokens=["hot", str(other_path)],
            anchor_id="hot:n1",
            before=1,
            after=1,
        )


def test_graph_neighborhood_root_anchor_has_no_parent(tmp_path):
    from toas.operator_api import graph_text

    events_path, _other_path = _write_graph_neighbor_fixture(tmp_path)

    out = graph_text(
        events_path=events_path,
        anchor_id="n1",
        before=2,
        after=0,
    )
    assert "n1" in out.text


def test_graph_stitch_diagnostics_explain_not_required(monkeypatch):
    from toas.graph_stitch_edges import SelectedScopeLcpStitch
    from toas.operator_api import _graph_stitch_diagnostic_lines

    monkeypatch.setattr(
        "toas.operator_api.selected_scope_lcp_stitch",
        lambda _histories: SelectedScopeLcpStitch(required=False, nodes=(), reason="single_source"),
    )

    lines = _graph_stitch_diagnostic_lines([("hot", [])], enabled=True)

    assert lines == ["stitch-diagnostics: not required (single_source)"]


def test_graph_stitch_diagnostics_explain_unavailable(monkeypatch):
    from toas.graph_stitch_edges import SelectedScopeLcpStitch
    from toas.operator_api import _graph_stitch_diagnostic_lines

    monkeypatch.setattr(
        "toas.operator_api.selected_scope_lcp_stitch",
        lambda _histories: SelectedScopeLcpStitch(required=True, nodes=(), reason="mocked_reason"),
    )

    lines = _graph_stitch_diagnostic_lines([("hot", []), ("other", [])], enabled=True)

    assert lines == ["stitch-diagnostics: unavailable (mocked_reason)"]


def test_graph_stitch_diagnostics_explain_empty_common_prefix(monkeypatch):
    from toas.graph_stitch_edges import SelectedScopeLcpStitch
    from toas.operator_api import _graph_stitch_diagnostic_lines

    monkeypatch.setattr(
        "toas.operator_api.selected_scope_lcp_stitch",
        lambda _histories: SelectedScopeLcpStitch(required=True, nodes=(), reason=None),
    )

    lines = _graph_stitch_diagnostic_lines([("hot", []), ("other", [])], enabled=True)

    assert lines == ["stitch-diagnostics: no common prefix across selected sources"]


def test_graph_message_events_preserves_unidentified_records_across_selected_sources():
    from toas.projection_selection import qualified_message_events_for_selected_sources

    events_no_id = [{"kind": "anchor", "payload": {}}]

    res = qualified_message_events_for_selected_sources([("hot", events_no_id), ("other", [])])

    assert res == events_no_id


def test_single_source_message_integrity_allows_missing_hot_file(tmp_path):
    from toas.projection_selection import ensure_single_source_message_integrity

    nonexistent = tmp_path / "nonexistent.jsonl"

    ensure_single_source_message_integrity(nonexistent)


def test_source_local_message_integrity_refuses_missing_parent():
    from toas.projection_selection import ensure_events_have_source_local_message_integrity

    corrupt_events = [{"id": "n2", "parent": "n1", "role": "user", "content": "corrupt"}]

    with pytest.raises(SystemExit, match="references missing parent"):
        ensure_events_have_source_local_message_integrity(corrupt_events)


def test_source_local_message_integrity_refuses_duplicate_siblings():
    from toas.projection_selection import ensure_events_have_source_local_message_integrity

    corrupt_events = [
        {"id": "n1", "parent": "n0", "role": "user", "content": "same"},
        {"id": "n2", "parent": "n0", "role": "user", "content": "same"},
    ]

    with pytest.raises(
        SystemExit, match=r"fatal durable-history corruption: duplicate_sibling.*'n1' and 'n2'"
    ):
        ensure_events_have_source_local_message_integrity(corrupt_events)


@pytest.mark.parametrize("existing_tip", [False, True])
def test_step_keeps_selected_parent_when_other_step_commits_during_generation(
    tmp_path, monkeypatch, existing_tip
):
    from toas.graph import message_lineage, read_log, write_message_events

    monkeypatch.chdir(tmp_path)
    journal = str(tmp_path / ".toas/events.jsonl")
    prefix = ""
    selected = "n0"
    if existing_tip:
        prior = write_message_events(
            journal,
            [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "prior"},
            ],
        )
        selected = prior[-1]["id"]
        prefix = "## TOAS:USER\n\nfirst\n\n## TOAS:ASSISTANT\n\nprior\n\n"

    def generate(*args, **kwargs):
        write_message_events(
            journal,
            [
                {"parent": selected, "role": "user", "content": "other"},
                {"role": "assistant", "content": "other answer"},
            ],
        )
        return {"role": "assistant", "content": "mine"}

    step_once(session_text=prefix + "## TOAS:USER\n\nsubmitted\n", generate=generate)
    events = read_log(journal)
    submitted = next(e for e in events if e.get("content") == "submitted")
    assert submitted["parent"] == selected
    assert [e["content"] for e in message_lineage(events)][-2:] == ["submitted", "mine"]
    assert all("other" not in e["content"] for e in message_lineage(events))
