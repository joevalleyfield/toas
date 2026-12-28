from __future__ import annotations

import builtins
from pathlib import Path

import pytest

import conftest


def test_is_write_mode_distinguishes_read_and_write_shapes():
    assert conftest._is_write_mode(None) is True
    assert conftest._is_write_mode("r") is False
    assert conftest._is_write_mode("rb") is False
    assert conftest._is_write_mode("w") is True
    assert conftest._is_write_mode("a+") is True


@pytest.mark.parametrize("name", ["session.md", "events.jsonl", "error.log"])
def test_guard_live_repo_write_rejects_relative_and_absolute_paths(tmp_path, monkeypatch, name):
    monkeypatch.chdir(tmp_path)
    protected = tmp_path / ".toas" / name
    for path in (protected, f".toas/{name}", bytes(f".toas/{name}", "utf-8")):
        with pytest.raises(AssertionError, match=f"Refusing to write live repo .toas/{name}"):
            conftest._guard_live_repo_write(path, protected=protected, mode="a+b")


def test_guard_live_repo_write_ignores_non_write_modes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    protected = (tmp_path / ".toas" / "session.md").resolve()

    conftest._guard_live_repo_write(".toas/session.md", protected=protected, mode="r")
    conftest._guard_live_repo_write(Path(".toas/session.md"), protected=protected, mode="rb")
    conftest._guard_live_repo_write(builtins.open, protected=protected, mode="r")


def test_guard_live_repo_write_ignores_other_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    protected = (tmp_path / ".toas" / "session.md").resolve()

    conftest._guard_live_repo_write(".toas/other.md", protected=protected, mode="w")
    conftest._guard_live_repo_write(Path(".toas/other.md"), protected=protected, mode="w")


def test_isolate_user_config_fixture_isolates_home_and_cleans_up(tmp_path):
    from toas.config import discover_config_paths

    home = Path.home()
    assert home != Path("/Users/tim")
    paths = discover_config_paths(workdir=tmp_path)
    assert paths[0].is_relative_to(home)
    assert paths[1].is_relative_to(home)


def test_isolate_user_config_cleans_isolated_dir(tmp_path):
    test_home = tmp_path / "mock_home"
    test_home.mkdir()
    (test_home / "sample.txt").write_text("content", encoding="utf-8")
    sub_dir = test_home / "subdir"
    sub_dir.mkdir()
    (sub_dir / "nested.txt").write_text("nested", encoding="utf-8")

    assert (test_home / "sample.txt").exists()
    assert (test_home / "subdir").exists()

    conftest._clean_isolated_user_home(test_home)

    assert not (test_home / "sample.txt").exists()
    assert not (test_home / "subdir").exists()
