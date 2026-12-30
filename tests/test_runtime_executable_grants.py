from __future__ import annotations

import io
import json
import os
import sys
import tempfile

import pytest

from toas.runtime.executable_grants import ExecutableGrantPolicy, evaluate_executable_grant


def test_matchers_are_ordered_and_stop_at_first_decision():
    calls: list[str] = []

    def abstain(argv):
        calls.append(f"abstain:{argv[0]}")
        return None

    def allow(argv):
        calls.append(f"allow:{argv[1]}")
        return True

    def should_not_run(argv):
        calls.append("unexpected")
        return False

    decision = ExecutableGrantPolicy(
        prefix_matchers={"uv": (abstain, allow, should_not_run)},
    ).evaluate(("uv", "run", "pytest"))

    assert decision.allowed is True
    assert decision.source == "matcher"
    assert decision.prefix == "uv"
    assert decision.matcher_index == 1
    assert calls == ["abstain:uv", "allow:run"]


def test_explicit_deny_can_precede_allow_all_with_default_deny():
    def deny_pytest(argv):
        return False if argv[1:] == ("run", "pytest") else None

    def allow_all(argv):
        return True

    policy = ExecutableGrantPolicy(
        default=False,
        prefix_matchers={"uv": (deny_pytest, allow_all)},
    )

    assert policy.evaluate(("uv", "run", "pytest")).allowed is False
    assert policy.evaluate(("uv", "run", "python")).allowed is True


def test_default_allow_supports_blacklist_and_unmatched_prefix_uses_default():
    def deny_network(argv):
        return False if "--network" in argv else None

    policy = ExecutableGrantPolicy(
        default=True,
        prefix_matchers={"uv": (deny_network,)},
    )

    assert policy.evaluate(("uv", "run", "python")).allowed is True
    assert policy.evaluate(("uv", "run", "python", "--network")).allowed is False
    assert policy.evaluate(("jj", "status")).allowed is True


def test_helper_evaluates_a_prefix_indexed_policy():
    decision = evaluate_executable_grant(
        ("jj", "status"),
        prefix_matchers={"jj": (lambda argv: True,)},
    )

    assert decision == decision.__class__(
        allowed=True, source="matcher", prefix="jj", matcher_index=0
    )


@pytest.mark.parametrize("argv", [(), ("",), ("uv", None)])
def test_evaluator_rejects_invalid_argv(argv):
    with pytest.raises(ValueError, match=r"argv must be a non-empty sequence\[str\]"):
        ExecutableGrantPolicy().evaluate(argv)


def test_evaluator_rejects_invalid_matcher_decision():
    with pytest.raises(TypeError, match="must return bool or None"):
        ExecutableGrantPolicy(prefix_matchers={"uv": (lambda argv: "allow",)}).evaluate(("uv",))


def _make_request(tmp_path, **overrides):
    from toas.runtime.executable_grants import ExecutionContextAccessor, ExecutionRequest

    defaults = {
        "tool_name": "shell",
        "argv": ("ls",),
        "cwd": tmp_path,
        "env_overrides": {},
        "workspace_roots": (tmp_path,),
        "context_accessor": ExecutionContextAccessor(
            read_file=lambda _p: "", recent_turns=lambda _n: ()
        ),
        "intent": "inspect files",
    }
    defaults.update(overrides)
    return ExecutionRequest(**defaults)


def test_evaluate_request_payload_hook_precedence_and_validation(tmp_path):
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    policy = ExecutableGrantPolicy(
        default=False,
        prefix_matchers={"ls": (lambda argv: True,)},
        payload_hook=lambda req: False if req.script and "danger" in req.script else None,
    )
    assert policy.evaluate_request(_make_request(tmp_path)).allowed is True
    denied = policy.evaluate_request(
        _make_request(tmp_path, tool_name="python_script", argv=("python3",), script="danger()")
    )
    assert denied.allowed is False
    assert denied.source == "payload_hook"

    bad_policy = ExecutableGrantPolicy(payload_hook=lambda _req: "nope")  # type: ignore[arg-type, return-value]
    with pytest.raises(TypeError, match="payload_hook must return bool or None"):
        bad_policy.evaluate_request(_make_request(tmp_path))


def test_executable_grant_policy_merge(tmp_path):
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    base = ExecutableGrantPolicy(
        default=False,
        prefix_matchers={"ls": (lambda _argv: True,)},
        payload_hook=lambda req: True if req.intent == "base-allow" else None,
    )
    override = ExecutableGrantPolicy(
        default=False,
        prefix_matchers={"ls": (lambda argv: False if "-R" in argv else None,)},
        payload_hook=lambda req: False if req.intent == "override-deny" else None,
    )
    merged = base.merge(override)
    assert merged.evaluate(("ls",)).allowed is True
    assert merged.evaluate(("ls", "-R")).allowed is False
    assert merged.evaluate_request(_make_request(tmp_path, intent="override-deny")).allowed is False
    assert merged.evaluate_request(_make_request(tmp_path, intent="base-allow")).allowed is True

    hookless = ExecutableGrantPolicy(default=True).merge(ExecutableGrantPolicy(default=False))
    assert hookless.payload_hook is None
    assert hookless.default is False


def test_tools_execute_plan_passes_execution_request_to_payload_hook(tmp_path, monkeypatch):
    from toas import tools
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    monkeypatch.chdir(tmp_path)
    (tmp_path / "note.txt").write_text("context-body", encoding="utf-8")
    seen = []

    def hook(req):
        seen.append(
            (
                req.tool_name,
                req.argv,
                req.script,
                req.intent,
                req.runtime_source,
                req.cwd,
                req.env_overrides,
                req.resolved_executable,
                req.workspace_roots,
                req.context_accessor.read_file("note.txt"),
                req.context_accessor.recent_turns(5),
                req.session_path,
            )
        )
        if req.script and "forbidden" in req.script:
            return False
        return True

    policy = ExecutableGrantPolicy(default=False, payload_hook=hook)
    results = tools.execute_plan(
        [
            {
                "tool_name": "python_script",
                "intent": "print hello",
                "args": {"script": "print('hello')", "env": {"FOO": "bar"}},
            },
            {
                "tool_name": "python_script",
                "intent": "bad script",
                "args": {"script": "forbidden()"},
            },
            {"tool_name": "shell_script", "intent": "run echo", "args": {"script": "echo hi"}},
            {"tool_name": "shell", "intent": "say hi", "args": {"argv": ["echo", "ok"]}},
        ],
        default_shell_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        shell_allowed_commands=["echo"],
        executable_grant_policy=policy,
        continue_on_error=True,
    )
    assert results[0]["ok"] is True
    assert results[1]["ok"] is False
    assert results[2]["ok"] is True
    assert results[3]["ok"] is True
    assert not (tmp_path / ".toas" / "artifacts").exists()
    assert seen[0][0] == "python_script"
    assert seen[0][2] == "print('hello')"
    assert seen[0][3] == "print hello"
    assert seen[0][4] == "system-default"
    assert seen[0][5] == tmp_path.resolve()
    assert "FOO" not in seen[0][6]
    assert seen[0][7] is not None
    assert seen[0][8] == (tmp_path.resolve(),)
    assert seen[0][9] == "context-body"
    assert seen[0][10] == ()
    assert seen[0][11] is None
    assert seen[2][0] == "shell_script"
    assert seen[2][2] == "echo hi"
    assert seen[3][0] == "exec"
    assert seen[3][1] == ("echo", "ok")


def test_step_hook_reads_recent_submitted_turns_from_selected_session(
    tmp_path, monkeypatch, capsys
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    workspace = tmp_path / ".toas"
    workspace.mkdir()
    (workspace / "policy.py").write_text(
        """import json
from pathlib import Path

from toas.runtime.executable_grants import ExecutableGrantPolicy

def inspect(request):
    recent = request.context_accessor.recent_turns
    last = recent(1)
    if last:
        last[0]["content"] = "mutated hook copy"
    Path("seen.json").write_text(json.dumps({
        "path": str(request.session_path),
        "tail": recent(1),
        "all": recent(20),
        "empty": [recent(0), recent(-1)],
    }))
    return True

policy = ExecutableGrantPolicy(default=False, payload_hook=inspect)
""",
        encoding="utf-8",
    )
    session = tmp_path / "draft.md"
    session.write_text("## TOAS:ASSISTANT\n\nstale durable turn\n", encoding="utf-8")
    cli.run_step(session_path="draft.md")
    capsys.readouterr()
    journal = workspace / "events.jsonl"
    previous_journal = journal.read_bytes()
    authored = (
        b"## TOAS:USER\r\n\r\nauthored replacement\r\n\r\n"
        b"## TOAS:CHANNEL sidebar\r\n### TOAS:USER\r\nsecret pane\r\n## /TOAS:CHANNEL\r\n"
    )
    session.write_bytes(authored)
    plan = "```yaml\n- tool_name: shell\n  args: {argv: [echo, context-fixture]}\n```"
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"\n## TOAS:ASSISTANT\n\n{plan}\n"))
    cli.run_step(session_path="draft.md", stdin_mode=True)

    assistant_turn = {"role": "assistant", "content": plan}
    assert json.loads((tmp_path / "seen.json").read_text(encoding="utf-8")) == {
        "path": str(tmp_path.resolve() / "draft.md"),
        "tail": [assistant_turn],
        "all": [{"role": "user", "content": "authored replacement"}, assistant_turn],
        "empty": [[], []],
    }
    assert "context-fixture" in capsys.readouterr().out
    assert session.read_bytes() == authored
    updated_journal = journal.read_bytes()
    assert updated_journal.startswith(previous_journal)
    added = [json.loads(line) for line in updated_journal[len(previous_journal) :].splitlines()]
    request, result = [
        event for event in added if event.get("kind") in {"tool_request", "tool_result"}
    ]
    assert request["kind"] == "tool_request"
    assert result["kind"] == "tool_result"
    assert request["related_to"] == result["related_to"]


def test_shell_script_payload_hook_abstain_and_deny(tmp_path, monkeypatch):
    from toas import tools
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    monkeypatch.chdir(tmp_path)
    abstain_then_match = ExecutableGrantPolicy(
        default=False,
        prefix_matchers={"echo": (lambda _argv: True,)},
        payload_hook=lambda _req: None,
    )
    ok_res = tools.execute_plan(
        [{"tool_name": "shell_script", "args": {"script": "echo ok"}}],
        default_shell_cwd=str(tmp_path),
        shell_allowed_commands=["echo"],
        executable_grant_policy=abstain_then_match,
    )
    assert ok_res[0]["ok"] is True

    deny_policy = ExecutableGrantPolicy(default=True, payload_hook=lambda _req: False)
    deny_res = tools.execute_plan(
        [{"tool_name": "shell_script", "args": {"script": "echo blocked"}}],
        default_shell_cwd=str(tmp_path),
        shell_allowed_commands=["echo"],
        executable_grant_policy=deny_policy,
    )
    assert deny_res[0]["ok"] is False
    assert "payload_hook" in deny_res[0]["error"]


def test_executable_policy_authority_supersedes_legacy_allowlist(tmp_path, monkeypatch):
    from toas import tools
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    monkeypatch.chdir(tmp_path)
    policy = ExecutableGrantPolicy(
        default=False,
        prefix_matchers={"echo": (lambda _argv: True,)},
        payload_hook=lambda req: (
            True if req.tool_name == "shell_script" and "echo" in (req.script or "") else None
        ),
    )
    results = tools.execute_plan(
        [
            {"tool_name": "shell", "args": {"argv": ["echo", "no-glob-needed"]}},
            {"tool_name": "shell_script", "args": {"script": "{ echo grouped; }"}},
        ],
        default_shell_cwd=str(tmp_path),
        shell_allowed_commands=[],
        executable_grant_policy=policy,
    )
    assert results[0]["ok"] is True
    assert results[1]["ok"] is True


def test_shell_script_payload_hook_rejects_an_invalid_decision(tmp_path):
    from toas import tools
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    def invalid_hook(_request):
        return "invalid"

    result = tools.execute_plan(
        [{"tool_name": "shell_script", "args": {"script": "touch unexpected-marker"}}],
        default_shell_cwd=str(tmp_path),
        shell_allowed_commands=["touch"],
        executable_grant_policy=ExecutableGrantPolicy(default=True, payload_hook=invalid_hook),
    )

    assert not result[0]["ok"]
    assert "executable grant payload_hook must return bool or None" in result[0]["error"]
    assert not (tmp_path / "unexpected-marker").exists()


def test_payload_accessor_stays_within_request_roots_in_unbounded_tool_mode(tmp_path):
    from toas import tools
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    root = tmp_path / "workspace"
    root.mkdir()
    other_root = tmp_path / "additional"
    other_root.mkdir()
    (root / "inside.txt").write_text("inside", encoding="utf-8")
    (other_root / "inside.txt").write_text("additional", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    requests = []

    def hook(request):
        requests.append(request)
        read_file = request.context_accessor.read_file
        assert read_file("inside.txt") == "inside"
        assert read_file("../additional/inside.txt") == "additional"
        for path in ("../outside.txt", str(tmp_path / "outside.txt")):
            with pytest.raises(RuntimeError, match="outside workspace"):
                read_file(path)
        return True

    [result] = tools.execute_plan(
        [{"tool_name": "shell", "args": {"argv": ["echo", "ok"]}}],
        default_shell_cwd=str(root),
        workspace_roots=[str(root), str(other_root)],
        workspace_mode="unbounded",
        shell_allowed_commands=["echo"],
        executable_grant_policy=ExecutableGrantPolicy(payload_hook=hook),
    )

    assert result["ok"] is True
    [request] = requests
    assert request.context_accessor.read_file("inside.txt") == "inside"
    with pytest.raises(RuntimeError, match="outside workspace"):
        request.context_accessor.read_file("../outside.txt")


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX shebang launcher")
@pytest.mark.parametrize(
    "tool_name",
    ["shell", "shell_script", "python_script", "powershell_script", "interpreter_script"],
)
def test_payload_hook_observes_prepared_child_launch(tmp_path, monkeypatch, tool_name):
    from pathlib import Path

    from toas import tools
    from toas.runtime.executable_grants import ExecutableGrantPolicy

    tmp_path = tmp_path.resolve()
    child = tmp_path / "child"
    child.mkdir()
    bin_dir = child / "bin"
    bin_dir.mkdir()
    launcher = bin_dir / "cycle-probe"
    launcher.write_text(
        '#!/bin/sh\nprintf \'%s|%s|%s|%s|%s\\n\' "$0" "$PWD" "$1" "$CYCLE_TAG" "${CYCLE_DROP-unset}"\n',
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CYCLE_DROP", "host")
    requests = []
    matched = []

    def hook(request):
        requests.append(request)
        if tool_name in {"python_script", "powershell_script", "interpreter_script"}:
            assert not Path(request.launch_argv[-1]).exists()
        with pytest.raises(TypeError):
            request.env["CYCLE_TAG"] = "unexpected"

    policy = ExecutableGrantPolicy(
        payload_hook=hook,
        prefix_matchers={
            "cycle-probe": (lambda argv: matched.append(tuple(argv)) or True,),
            "echo": (lambda _: True,),
        },
    )
    (tmp_path / "toas.toml").write_text(
        f"""
[[shell.environment.profiles]]
name = "fixture"
variables = {{ CYCLE_TAG = "profile" }}

[[shell.environment.bindings]]
selector = "exact:{launcher.as_posix()}"
profile = "fixture"
mode = "replace"
""",
        encoding="utf-8",
    )
    argv = ["cycle-probe", "original-argument"]
    args = {"cwd": "child"}
    if tool_name == "shell":
        args["argv"] = argv
    else:
        args.update(script="echo fixture", runtime=argv)
    if tool_name == "interpreter_script":
        args["language"] = "example"
    if tool_name in {"shell", "shell_script"}:
        args["env"] = {"CYCLE_TAG": "tool"}
    [result] = tools.execute_plan(
        [{"tool_name": tool_name, "args": args}],
        default_shell_cwd=str(tmp_path),
        workspace_roots=[str(tmp_path)],
        executable_grant_policy=policy,
        default_process_env={"PATH": os.pathsep.join(("missing", "bin")), "CYCLE_DROP": None},
    )

    assert result["ok"], result
    [request] = requests
    assert request.resolved_executable == str(launcher)
    assert request.cwd == child
    assert request.env == {"CYCLE_TAG": "profile", "PATH": ""}
    assert request.env_overrides["CYCLE_DROP"] is None
    assert request.launch_argv[:2] == (str(launcher), "original-argument")
    if tool_name == "shell_script":
        assert request.launch_argv[2:] == ("echo fixture",)
    elif tool_name != "shell":
        assert request.launch_argv[2:] == (result["script_path"],)
        assert Path(result["script_path"]).parent == tmp_path / ".toas" / "scratch"
        assert Path(result["script_path"]).exists()
    assert matched == [tuple(argv)]
    assert result["stdout"] == f"{launcher}|{child}|original-argument|profile|unset"


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX shebang launcher")
@pytest.mark.parametrize("overlay", ["", None])
def test_shell_hook_resolves_empty_or_unset_path(tmp_path, monkeypatch, overlay):
    from toas import tools

    monkeypatch.chdir(tmp_path)
    child = tmp_path / "child"
    child.mkdir()
    launcher = child / "cycle-child-only"
    launcher.write_text("#!/bin/sh\nprintf fixture\n", encoding="utf-8")
    launcher.chmod(0o755)
    requests = []
    policy = ExecutableGrantPolicy(default=True, payload_hook=requests.append)

    [result] = tools.execute_plan(
        [{"tool_name": "shell", "args": {"argv": [launcher.name], "cwd": "child"}}],
        default_shell_cwd=str(tmp_path),
        executable_grant_policy=policy,
        default_process_env={"PATH": overlay},
    )

    [request] = requests
    if overlay is None:
        assert not result["ok"]
        assert "No such file or directory" in result["error"]
        assert request.resolved_executable is None
        assert "PATH" not in request.env
    else:
        assert result["stdout"] == "fixture"
        assert request.resolved_executable == str(launcher)
        assert request.env["PATH"] == ""


def test_denied_file_script_does_not_create_prepared_artifact(tmp_path):
    from pathlib import Path

    from toas import tools

    paths = []

    def deny(request):
        path = Path(request.launch_argv[-1])
        assert not path.exists()
        paths.append(path)
        return False

    [result] = tools.execute_plan(
        [{"tool_name": "python_script", "args": {"script": "print('fixture')"}}],
        default_shell_cwd=str(tmp_path),
        executable_grant_policy=ExecutableGrantPolicy(payload_hook=deny),
    )
    assert not result["ok"]
    assert "payload_hook" in result["error"]
    [path] = paths
    assert path.parent == tmp_path / ".toas" / "scratch"
    assert not path.exists()


def test_state_pending_tools_evaluate_policy_hook_with_session_context(
    tmp_path, monkeypatch, capsys
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    (toas_dir / "config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    (toas_dir / "policy.py").write_text(
        """import json
from pathlib import Path
from toas.runtime.executable_grants import ExecutableGrantPolicy

def inspect(request):
    Path("seen.json").write_text(json.dumps({
        "path": str(request.session_path),
        "turns": request.context_accessor.recent_turns(5),
    }), encoding="utf-8")
    return request.argv == ("echo", "allowed")

policy = ExecutableGrantPolicy(default=False, payload_hook=inspect)
""",
        encoding="utf-8",
    )
    session = tmp_path / "draft.md"
    denied_text = (
        "## TOAS:USER\n\nCheck draft.\n\n"
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Test policy\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args: {argv: [echo, blocked]}\n"
    )
    session.write_text(denied_text, encoding="utf-8")
    cli.run_step(session_path="draft.md")
    denied_out = capsys.readouterr().out
    assert "grant policy payload_hook" in denied_out
    seen = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert seen["path"] == str(session.resolve())
    assert len(seen["turns"]) == 2
    assert seen["turns"][0] == {"role": "user", "content": "Check draft."}
    assert seen["turns"][1]["role"] == "state"

    allowed_text = denied_text.replace("blocked", "allowed")
    session.write_text(allowed_text, encoding="utf-8")
    cli.run_step(session_path="draft.md")
    allowed_out = capsys.readouterr().out
    assert "[OK] exec: exit=0" in allowed_out
    assert "allowed" in allowed_out


def test_state_approve_overrides_denying_policy_hook_and_expires_when_removed(
    tmp_path, monkeypatch, capsys
):
    from toas import cli

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    (toas_dir / "config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    (toas_dir / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "policy = ExecutableGrantPolicy(default=False, payload_hook=lambda _req: False)\n",
        encoding="utf-8",
    )
    base_state = (
        "## TOAS:STATE [[alpha]]\n\n"
        "state:\n  goal: Approve override\n"
        "pending_tools:\n"
        "- tool_name: shell\n"
        "  args: {argv: [echo, approved-echo]}\n"
        "- tool_name: python_script\n"
        "  args: {script: \"print('approved-python')\"}\n"
    )
    session = toas_dir / "session.md"
    session.write_text(base_state + "\n## TOAS:CONTROL\n\n/approve\n", encoding="utf-8")
    cli.run_step()
    approved_out = capsys.readouterr().out
    assert "approved-echo" in approved_out
    assert "approved-python" in approved_out
    assert "Added session shell grants: []" not in approved_out
    assert approved_out.lstrip().startswith("## TOAS:USER\n")

    # Removing /approve restores policy enforcement on the state batch.
    session.write_text(base_state, encoding="utf-8")
    cli.run_step()
    denied_out = capsys.readouterr().out
    assert "grant policy payload_hook" in denied_out


def test_control_run_bypasses_policy_renders_under_user_and_feeds_llm_input(
    tmp_path, monkeypatch, capsys
):
    from toas import cli, cli_session_commands
    from toas.graph import message_lineage, project_llm_input_from_messages, read_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    (toas_dir / "config.toml").write_text(
        '[shell]\nallowed_commands = ["echo"]\n', encoding="utf-8"
    )
    (toas_dir / "policy.py").write_text(
        """from pathlib import Path
from toas.runtime.executable_grants import ExecutableGrantPolicy

def deny(_req):
    Path("hook_called.txt").write_text("yes", encoding="utf-8")
    return False

policy = ExecutableGrantPolicy(default=False, payload_hook=deny)
""",
        encoding="utf-8",
    )
    plan = (
        "```yaml\n"
        "- tool_name: shell\n"
        "  args: {argv: [uname]}\n"
        "- tool_name: python_script\n"
        "  args: {script: \"print('ctrl-py')\"}\n"
        "```\n"
    )
    base = f"## TOAS:USER\n\nCheck environment.\n\n## TOAS:ASSISTANT\n\n{plan}\n"
    session = toas_dir / "session.md"
    session.write_text(base + "## TOAS:CONTROL\n\n/run p1\n", encoding="utf-8")
    outcome = cli_session_commands.run_step()
    capsys.readouterr()
    run_out = outcome.rendered_text or ""
    assert not (tmp_path / "hook_called.txt").exists()
    assert run_out.lstrip().startswith("## TOAS:USER\n")
    assert "## TOAS:CONTROL" not in run_out
    assert "[OK] exec: exit=0" in run_out
    assert "ctrl-py" in run_out

    # Ordinary operator command in CONTROL still renders under ## TOAS:CONTROL.
    session.write_text(base + "## TOAS:CONTROL\n\n/pwd\n", encoding="utf-8")
    cli.run_step()
    pwd_out = capsys.readouterr().out
    assert "## TOAS:CONTROL\n\n### RESULT" in pwd_out

    # Adopting the CONTROL /run output gives llm-input an uninterrupted assistant -> user RESULT exchange.
    session.write_text(base + "## TOAS:CONTROL\n\n/run p1\n\n" + run_out, encoding="utf-8")
    cli_session_commands.run_step(
        generate_override=lambda _w: {"role": "assistant", "content": "Done."}
    )
    capsys.readouterr()
    events = read_log(str(toas_dir / "events.jsonl"))
    lineage = message_lineage(events)
    projected = project_llm_input_from_messages(lineage)
    assert [msg["role"] for msg in projected] == ["user", "assistant", "user", "assistant"]
    assert "### RESULT" in projected[2]["content"]
    assert "ctrl-py" in projected[2]["content"]
    assert all(
        "TOAS:CONTROL" not in msg["content"] and "/run p1" not in msg["content"]
        for msg in projected
    )


def test_non_executable_control_turn_renders_blank_user_turn(tmp_path, monkeypatch, capsys):
    from toas import cli
    from toas.graph import message_lineage, read_log

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    session = toas_dir / "session.md"
    session.write_text(
        "## TOAS:USER\n\nHello\n\n## TOAS:CONTROL\n\nOperator note.\n", encoding="utf-8"
    )

    cli.run_step()
    out = capsys.readouterr().out
    assert out == "## TOAS:USER\n\n\n\n"
    lineage = message_lineage(read_log(str(toas_dir / "events.jsonl")))
    assert [(m["role"], m["content"]) for m in lineage] == [
        ("user", "Hello"),
        ("control", "Operator note."),
    ]


def test_policy_init_and_unbounded_workspace_mode_with_cd(tmp_path, monkeypatch, capsys):
    from toas import cli_session_commands
    from toas.cli_policy_commands import run_cli_policy

    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    monkeypatch.chdir(workspace)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    run_cli_policy(["init"], print_fn=lambda *_a: None)

    session = workspace / ".toas" / "session.md"
    session.write_text(
        "## TOAS:CONTROL\n\n"
        "/workspace mode unbounded\n"
        f"/cd {outside}\n\n"
        "## TOAS:ASSISTANT\n\n"
        "```yaml\n- tool_name: shell\n  args: {argv: [pwd]}\n```\n",
        encoding="utf-8",
    )
    cli_session_commands.run_step(stream_stdout_enabled=False)
    out = capsys.readouterr().out
    assert "[OK] exec: exit=0" in out
    resolved = outside.resolve()
    expected_paths = {str(resolved), resolved.as_posix()}
    if resolved.drive:
        expected_paths.add(f"/{resolved.drive[0].lower()}{resolved.as_posix()[2:]}")
    if sys.platform == "win32":
        temp_root = type(resolved)(tempfile.gettempdir()).resolve()
        if resolved.is_relative_to(temp_root):
            expected_paths.add(f"/tmp/{resolved.relative_to(temp_root).as_posix()}")
    assert any(candidate in out for candidate in expected_paths), out

    # A strict root-pinned hook (respect_unbounded=False default) still denies under unbounded mode.
    (workspace / ".toas" / "policy.py").write_text(
        "from toas.runtime.executable_grants import ExecutableGrantPolicy\n"
        "from toas.runtime.matchers import base_read_only_policy, require_workspace_paths\n"
        "policy = base_read_only_policy().merge(\n"
        "    ExecutableGrantPolicy(default=False, payload_hook=require_workspace_paths())\n"
        ")\n",
        encoding="utf-8",
    )
    cli_session_commands.run_step(stream_stdout_enabled=False)
    denied = capsys.readouterr().out
    assert "grant policy payload_hook" in denied


def test_session_path_composes_with_call_environment_before_grant_and_launch(tmp_path, monkeypatch):
    import sys

    from toas import tools
    from toas.step import resolve_effective_env_modifiers

    monkeypatch.chdir(tmp_path)
    directory = tmp_path / "boost dlls"
    directory.mkdir()
    test_vars = [
        {"role": "user", "content": f'/env path prepend "{directory}"\n/env set TEST_VAR session'}
    ]
    env = resolve_effective_env_modifiers(test_vars)
    args = {
        "argv": [
            sys.executable,
            "-c",
            "import os; print(os.environ['PATH'], os.environ['TEST_VAR'])",
        ],
        "env": {"PATH": "tool-path", "TEST_VAR": "call"},
    }
    request = []
    [result] = tools.execute_plan(
        [{"tool_name": "exec", "args": args}],
        default_shell_cwd=str(tmp_path),
        executable_grant_policy=ExecutableGrantPolicy(default=True, payload_hook=request.append),
        default_process_env=env,
    )
    path = os.pathsep.join([str(directory), "tool-path"])
    assert request[0].env["PATH"] == path
    assert result["stdout"] == f"{path} session"
    assert args["env"]["TEST_VAR"] == "call"
    user_result = tools.execute_shell_call(
        args, context="user", base_cwd=str(tmp_path), env_overrides=env
    )
    assert user_result["stdout"] == result["stdout"]
