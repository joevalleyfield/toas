from pathlib import Path

import pytest

from toas import cli, tools
from toas.tools_cluster.error_guidance import active_tool_visibility


def _step(path: Path, capsys, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    cli.run_step(session_path=str(path), offline=True)
    return capsys.readouterr().out


def _setup(tmp_path, monkeypatch, mode):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "toas.toml").write_text(
        f"""[shell.environment]
mode = "{mode}"
active = ["cache", "project"]
[[shell.environment.profiles]]
name = "cache"
path_prepend = ["/cache-private"]
variables = {{ PATH = "/first-private", UV_CACHE_DIR = "cache-private" }}
[[shell.environment.profiles]]
name = "project"
variables = {{ PATH = "/project-private", UV_CACHE_DIR = "project-private" }}
path_append = ["/last-private"]
[[shell.environment.profiles]]
name = "boost"
path_prepend = ["/boost-private"]
variables = {{ BOOST_ROOT = "boost-private" }}
[[shell.environment.bindings]]
selector = "exact:/binding-private"
profile = "cache"
mode = "replace"
""",
        encoding="utf-8",
    )
    return tmp_path / "session.md"


@pytest.mark.parametrize("mode", ["inherit", "replace"])
def test_operator_and_assistant_inspect_same_effective_settings(
    tmp_path, monkeypatch, capsys, mode
):
    path = _setup(tmp_path, monkeypatch, mode)
    submitted = """## TOAS:USER
/env use boost
/env set BOOST_ROOT session-private
/env path prepend /session-private
/env show
"""
    shown = _step(path, capsys, submitted)
    assert "PATH: profile project (workspace) -> profile boost (session)" in shown
    assert "PATH: profile cache" not in shown
    assert ("BOOST_ROOT: set via session" in shown) == (mode == "inherit")
    assert ("ignored" in shown) == (mode == "replace")
    assert "Executable bindings:" in shown
    assert "/session-private" in shown
    assert "session-private" not in shown.replace("/session-private", "")
    for action in ("list", "show"):
        plan = f"## TOAS:ASSISTANT\n```yaml\noperation: env\narguments:\n  action: {action}\n```\n"
        result = _step(path, capsys, submitted + "\n" + shown + "\n" + plan)
        assert "[OK] env:" in result
        assert "private" not in result
        assert "boost" in result and "session" in result
        assert "cache" in result and "workspace" in result
        if action == "show":
            assert "PATH: profile project (workspace) -> profile boost (session)" in result
            assert ("BOOST_ROOT: set via session" in result) == (mode == "inherit")
            assert ("ignored" in result) == (mode == "replace")
        assert "replace" in result
        assert "exact" in result
        assert str(tmp_path) not in result


def test_environment_tool_refuses_unscoped_or_hidden_access_and_mutation():
    call = {"tool_name": "env", "args": {"action": "show"}}
    with pytest.raises(RuntimeError, match="unavailable"):
        tools.execute_call(call)
    with active_tool_visibility(visible_tools=("read_file",)):
        with pytest.raises(RuntimeError, match="unavailable"):
            tools.execute_call(call)
    for args in ({"action": "use"}, {"action": "list", "profile": "boost"}):
        with pytest.raises(RuntimeError, match="list or show"):
            tools.execute_call({**call, "args": args})


def test_inspection_in_state_and_channel_uses_config_not_main_session_edits(
    tmp_path, monkeypatch, capsys
):
    path = _setup(tmp_path, monkeypatch, "inherit")
    plan = "## TOAS:ASSISTANT\n```yaml\noperation: env\narguments: {action: show}\n```\n"
    channel = _step(
        path,
        capsys,
        "## TOAS:USER\n/env use boost\n/env set FROM_MAIN hidden\n## TOAS:CHANNEL review\n#" + plan,
    )
    assert "[OK] env:" in channel
    assert "profile project" in channel and "FROM_MAIN" not in channel
    assert "profile boost" not in channel and "private" not in channel
    state = _step(
        tmp_path / "state.md",
        capsys,
        "## TOAS:STATE/1\n\nstate: {goal: inspect}\npending_tools:\n"
        "  - tool_name: env\n    args: {action: show}\n",
    )
    assert "profile project" in state and "private" not in state


def test_assistant_inspection_honors_visibility_and_redirection(tmp_path, monkeypatch, capsys):
    path = _setup(tmp_path, monkeypatch, "inherit")
    plan = "## TOAS:ASSISTANT\n```yaml\noperation: env\narguments: {action: show}\n"
    output = _step(
        path,
        capsys,
        plan.replace(
            "arguments: {action: show}", "arguments: {action: show, out: should-not-write.txt}"
        )
        + "```\n",
    )
    assert "redirection is unavailable" in output
    assert not (tmp_path / "should-not-write.txt").exists()
    cfg = tmp_path / "toas.toml"
    cfg.write_text(cfg.read_text() + '\n[capability_advertisement]\nhidden_tools = ["env"]\n')
    output = _step(path, capsys, plan + "```\n")
    assert "unavailable" in output and "profile project" not in output


def test_windows_profile_keys_share_the_launch_identity(tmp_path, monkeypatch, capsys):
    path = _setup(tmp_path, monkeypatch, "inherit")
    config = tmp_path / "toas.toml"
    config.write_text(
        config.read_text()
        .replace("PATH =", "Path =", 1)
        .replace("UV_CACHE_DIR =", "uv_cache_dir =", 1)
    )
    monkeypatch.setattr("toas.runtime.environment_presentation.is_windows_env", lambda: True)
    shown = _step(path, capsys, "## TOAS:USER\n/env show\n")
    winners = shown.split("Winning scopes:")[1]
    assert "profile cache" not in winners
    assert "UV_CACHE_DIR: profile project" in winners
    assert "PATH: profile project" in winners


def test_channel_respects_enclosing_policy_and_hides_path_like_labels(
    tmp_path, monkeypatch, capsys
):
    from toas.runtime.environment_policy import (
        EnvironmentPolicy,
        EnvironmentProfile,
        active_environment_policy,
    )
    from toas.runtime.session_environment import resolve_effective_environment_policy

    path = _setup(tmp_path, monkeypatch, "inherit")
    profile = EnvironmentProfile("C:/sensitive", variables=(("SECRET", "private"),))
    policy, _ = resolve_effective_environment_policy(
        [], EnvironmentPolicy(profiles=(profile,), active=(profile.name,))
    )
    with active_environment_policy(policy):
        result = _step(
            path,
            capsys,
            "## TOAS:CHANNEL review\n### TOAS:ASSISTANT\n"
            "```yaml\noperation: env\narguments: {action: show}\n```\n",
        )
    assert "profile [hidden]" in result and "SECRET" in result
    assert "sensitive" not in result and "private" not in result and "project" not in result


def test_failed_mixed_turn_only_exposes_accepted_environment(tmp_path, monkeypatch, capsys):
    path = _setup(tmp_path, monkeypatch, "inherit")
    submitted = """## TOAS:USER
/env set ACCEPTED yes
```yaml
operation: read_file
arguments: {path: missing.txt}
```
/env set SKIPPED no
"""
    result = _step(path, capsys, submitted)
    assert "[ERROR]" in result
    plan = "## TOAS:ASSISTANT\n```yaml\noperation: env\narguments: {action: show}\n```\n"
    # Decline the projected retry and inspect the original accepted prefix.
    kept = result.split("Retry failed operation", 1)[0].rsplit("## TOAS:USER", 1)[0]
    shown = _step(path, capsys, submitted + "\n" + kept + "\n" + plan)
    assert "ACCEPTED: set via session" in shown
    assert "SKIPPED" not in shown
