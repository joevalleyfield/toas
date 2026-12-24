"""Tests for scoped /config set and /config unset persistence."""

from __future__ import annotations

from pathlib import Path

import pytest
import tomllib

from toas import step as step_mod
from toas.config import OperatorConfig, config_from_discovered_paths
from toas.runtime.operator_command_config_help import handle_config_help_commands
from toas.runtime.operator_command_context import OperatorCommandContext
from toas.runtime.scoped_config import resolve_scoped_config_path, write_scoped_config_value


def _make_context(workdir: Path) -> OperatorCommandContext:
    return OperatorCommandContext(
        config=OperatorConfig(),
        command_cwd=str(workdir),
        working=[],
        events=[],
        config_sources={},
        workspace_mode="bounded",
        workspace_roots=[str(workdir)],
        previous_command_cwd=None,
        execute=lambda _call: {},
        frontier_role="user",
        transcript="",
        already_executed_indices=set(),
    )


def _run_config(args: list[str], *, context: OperatorCommandContext) -> list[dict]:
    return handle_config_help_commands("config", args, step_mod=step_mod, context=context)


def test_config_set_and_unset_user_scope_round_trip(monkeypatch, tmp_path):
    home = tmp_path / "home"
    workdir = tmp_path / "repo"
    home.mkdir()
    workdir.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    user_cfg = home / ".config" / "toas" / "config.toml"
    user_cfg.parent.mkdir(parents=True)
    user_cfg.write_text(
        'top_flag = true\n\n[llm]\nmodel = "qwen"\n\n[[llm.backends]]\nname = "local"\n\n[[llm.backends]]\nname = "backup"\n',
        encoding="utf-8",
    )

    context = _make_context(workdir)
    nodes = _run_config(
        [
            "set",
            "session.bootstrap_prompt_ref",
            "session-start/templates/pragmatic-fence-read_v1",
            "--scope",
            "user",
        ],
        context=context,
    )
    assert len(nodes) == 1
    assert "scope=user" in nodes[0]["content"]
    assert str(user_cfg.resolve()) in nodes[0]["content"]
    assert "policy_update" not in nodes[0]

    loaded = tomllib.loads(user_cfg.read_text(encoding="utf-8"))
    assert loaded["top_flag"] is True
    assert loaded["llm"]["model"] == "qwen"
    assert loaded["llm"]["backends"] == [{"name": "local"}, {"name": "backup"}]
    assert (
        loaded["session"]["bootstrap_prompt_ref"]
        == "session-start/templates/pragmatic-fence-read_v1"
    )

    effective = config_from_discovered_paths(workdir=workdir, home=home)
    assert (
        effective.session.bootstrap_prompt_ref == "session-start/templates/pragmatic-fence-read_v1"
    )

    unset_nodes = _run_config(
        ["unset", "session.bootstrap_prompt_ref", "--scope", "user"],
        context=context,
    )
    assert "scope=user" in unset_nodes[0]["content"]
    after_unset = tomllib.loads(user_cfg.read_text(encoding="utf-8"))
    assert "session" not in after_unset


def test_config_set_workspace_scope_and_validation_errors(monkeypatch, tmp_path):
    home = tmp_path / "home"
    workdir = tmp_path / "repo"
    home.mkdir()
    workdir.mkdir()
    monkeypatch.setenv("HOME", str(home))

    context = _make_context(workdir)
    nodes = _run_config(
        ["set", "generation.max_tokens", "2048", "--scope", "workspace"],
        context=context,
    )
    ws_cfg = workdir / ".toas" / "config.toml"
    assert str(ws_cfg.resolve()) in nodes[0]["content"]
    assert tomllib.loads(ws_cfg.read_text(encoding="utf-8")) == {"generation": {"max_tokens": 2048}}

    # Unsetting a non-existent section and unsetting the last key to empty document
    _run_config(
        ["unset", "extraction.yaml_position", "--scope", "workspace"],
        context=context,
    )
    _run_config(
        ["unset", "generation.max_tokens", "--scope", "workspace"],
        context=context,
    )
    _run_config(
        ["unset", "capability_advertisement.skill_allowlist", "--scope", "workspace"],
        context=context,
    )
    assert tomllib.loads(ws_cfg.read_text(encoding="utf-8")) == {}

    with pytest.raises(ValueError, match="usage: /config set"):
        _run_config(["set", "generation.max_tokens", "10", "--scope"], context=context)
    with pytest.raises(ValueError, match="invalid scope"):
        _run_config(["set", "generation.max_tokens", "10", "--scope", "bogus"], context=context)
    with pytest.raises(ValueError, match="invalid file config scope"):
        resolve_scoped_config_path("session", workdir=workdir)


def test_scoped_config_lock_and_non_table_errors(tmp_path):
    workdir = tmp_path / "repo"
    ws_cfg = workdir / ".toas" / "config.toml"
    ws_cfg.parent.mkdir(parents=True)
    ws_cfg.write_text('session = "not-a-table"\n', encoding="utf-8")

    with pytest.raises(ValueError, match="cannot update config"):
        write_scoped_config_value(
            "workspace",
            "session.bootstrap_prompt_ref",
            action="set",
            value="x",
            workdir=workdir,
        )
    # Unsetting under a non-table key is a safe no-op
    write_scoped_config_value(
        "workspace",
        "session.bootstrap_prompt_ref",
        action="unset",
        workdir=workdir,
    )

    lock_path = ws_cfg.with_name(f".{ws_cfg.name}.toas-lock")
    lock_path.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="cannot lock config"):
        write_scoped_config_value(
            "workspace",
            "generation.max_tokens",
            action="set",
            value=10,
            workdir=workdir,
        )


@pytest.mark.parametrize("action", ["set", "unset"])
def test_file_scope_preserves_nested_array_tables(tmp_path, action):
    path = tmp_path / ".toas" / "config.toml"
    path.parent.mkdir()
    original = """\
[[llm.backends]]
name = "local"
[llm.backends.generation]
max_tokens = 512
[[llm.backends]]
name = "backup"
[llm.backends.generation]
max_tokens = 128
"""
    path.write_text(original, encoding="utf-8")
    expected = tomllib.loads(original)
    context = _make_context(tmp_path)
    if action == "set":
        args = [action, "generation.max_retries", "3"]
        expected["generation"] = {"max_retries": 3}
    else:
        args = [action, "generation.max_retries"]
    nodes = _run_config([*args, "--scope", "workspace"], context=context)
    assert "scope=workspace" in nodes[0]["content"]
    assert tomllib.loads(path.read_text(encoding="utf-8")) == expected


def test_file_scope_serializes_tuple_setting_as_toml_array(tmp_path):
    context = _make_context(tmp_path)
    _run_config(
        [
            "set",
            "capability_advertisement.skill_allowlist",
            "read-file,workboard",
            "--scope",
            "workspace",
        ],
        context=context,
    )
    path = tmp_path / ".toas" / "config.toml"
    assert tomllib.loads(path.read_text(encoding="utf-8")) == {
        "capability_advertisement": {"skill_allowlist": ["read-file", "workboard"]},
    }


def test_file_scope_refuses_lossy_serialization_without_replacing_original(tmp_path):
    path = tmp_path / ".toas" / "config.toml"
    path.parent.mkdir()
    original = b"# keep this file intact\nrecorded_at = 2026-11-25\n"
    path.write_bytes(original)
    context = _make_context(tmp_path)
    with pytest.raises(ValueError, match="cannot preserve existing config values"):
        _run_config(["set", "generation.max_retries", "3", "--scope", "workspace"], context=context)
    assert path.read_bytes() == original
