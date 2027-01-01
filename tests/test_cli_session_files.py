from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from toas import cli_session_files as sf


def _captured_exec():
    calls: list[tuple[str, list[str]]] = []

    def _exec(prog, args):
        calls.append((prog, list(args)))

    return calls, _exec


def test_new_without_slug_creates_dated_empty_file(tmp_path, capsys):
    now = datetime(2026, 11, 11, 9, 5, 0)
    target = sf.run_new(None, workdir=tmp_path, now=now, print_fn=print)
    assert target == tmp_path / ".toas" / "session-261111-0905.md"
    assert target.exists()
    assert target.read_text() == ""
    captured = capsys.readouterr()
    assert captured.out.strip() == target.as_posix()
    assert "toas step --session" in captured.err
    assert "toas offline run --session" in captured.err
    assert not (tmp_path / ".toas/session.md").exists()


def test_new_with_slug_creates_dated_slug_file(tmp_path):
    now = datetime(2026, 11, 11, 9, 5, 0)
    target = sf.run_new("add-task", workdir=tmp_path, now=now, print_fn=lambda *a: None)
    assert target == tmp_path / ".toas" / "session-261111-0905-add-task.md"
    assert target.exists()


@pytest.mark.parametrize(("slug", "expected"), [("add-task", b"# Add Task\n"), (None, b"\n")])
def test_new_lf_writes_detectable_line_ending(tmp_path, slug, expected):
    target = sf.run_new(slug, lf=True, workdir=tmp_path)
    assert target.read_bytes() == expected


def test_new_collision_appends_ordinal(tmp_path):
    now = datetime(2026, 11, 11, 9, 5, 0)
    first = sf.run_new("x", workdir=tmp_path, now=now, print_fn=lambda *a: None)
    second = sf.run_new("x", workdir=tmp_path, now=now, print_fn=lambda *a: None)
    third = sf.run_new("x", workdir=tmp_path, now=now, print_fn=lambda *a: None)
    assert first.name == "session-261111-0905-x.md"
    assert second.name == "session-261111-0905-x-2.md"
    assert third.name == "session-261111-0905-x-3.md"


def test_new_lf_preserves_transcript_created_after_path_selection(tmp_path, monkeypatch):
    open_path = Path.open
    original = b"## TOAS:USER\r\n\r\nKeep this turn.\r\n"
    target = tmp_path / ".toas" / "session-261111-0905-x.md"

    def create_competing_file(path, mode, **kwargs):
        with open_path(path, "xb") as competing_file:
            competing_file.write(original)
        return open_path(path, mode, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", create_competing_file)
        with pytest.raises(SystemExit, match="session path already exists"):
            sf.run_new("x", lf=True, workdir=tmp_path, now=datetime(2026, 11, 11, 9, 5))

    assert target.read_bytes() == original


def test_new_rejects_invalid_slug(tmp_path):
    with pytest.raises(SystemExit, match="invalid slug"):
        sf.run_new("bad slug!", workdir=tmp_path, print_fn=lambda *a: None)


def test_new_edit_flag_hands_off_to_editor(tmp_path, monkeypatch):
    calls, exec_fn = _captured_exec()
    monkeypatch.setenv("TOAS_EDITOR", "ed")
    now = datetime(2026, 11, 11, 9, 5, 0)
    sf.run_new("x", edit=True, workdir=tmp_path, now=now, exec_fn=exec_fn, print_fn=lambda *a: None)
    assert calls == [("ed", ["ed", str(tmp_path / ".toas" / "session-261111-0905-x.md")])]


def test_edit_no_path_opens_most_recent_by_date_prefix(tmp_path):
    base = tmp_path / ".toas"
    base.mkdir()
    (base / "session-261110-0900-old.md").write_text("old")
    (base / "session-261111-0900-new.md").write_text("new")
    calls, exec_fn = _captured_exec()
    target = sf.run_edit(None, workdir=tmp_path, editor="ed", exec_fn=exec_fn)
    assert target.name == "session-261111-0900-new.md"
    assert calls and calls[0][1][1] == str(target)


def test_edit_mtime_tiebreak_on_equal_date_prefix(tmp_path):
    base = tmp_path / ".toas"
    base.mkdir()
    a = base / "session-261111-0900-a.md"
    b = base / "session-261111-0900-b.md"
    a.write_text("a")
    b.write_text("b")
    a_mtime = 1000.0
    b_mtime = 2000.0
    os.utime(a, (a_mtime, a_mtime))
    os.utime(b, (b_mtime, b_mtime))
    target = sf.run_edit(None, workdir=tmp_path, editor="ed", exec_fn=lambda *p: None)
    assert target.name == "session-261111-0900-b.md"


def test_edit_falls_back_to_session_md_when_no_dated_sessions(tmp_path):
    base = tmp_path / ".toas"
    base.mkdir()
    (base / "session.md").write_text("default")
    target = sf.run_edit(None, workdir=tmp_path, editor="ed", exec_fn=lambda *p: None)
    assert target == base / "session.md"


def test_edit_explicit_missing_path_errors_and_does_not_create(tmp_path):
    calls, exec_fn = _captured_exec()
    with pytest.raises(SystemExit, match="no such session"):
        sf.run_edit("missing.md", workdir=tmp_path, exec_fn=exec_fn)
    assert calls == []
    assert not (tmp_path / "missing.md").exists()


def test_editor_resolution_order(tmp_path, monkeypatch):
    monkeypatch.delenv("TOAS_EDITOR", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)
    assert sf._resolve_editor() == "vim"
    monkeypatch.setenv("EDITOR", "nano")
    assert sf._resolve_editor() == "nano"
    monkeypatch.setenv("TOAS_EDITOR", "ed")
    assert sf._resolve_editor() == "ed"


def test_edit_no_toas_dir_errors_without_creating(tmp_path):
    with pytest.raises(SystemExit, match="no such session"):
        sf.run_edit(None, workdir=tmp_path, exec_fn=lambda *p: None)
    assert not (tmp_path / ".toas").exists()


def test_edit_skips_non_dated_session_files(tmp_path):
    base = tmp_path / ".toas"
    base.mkdir()
    (base / "session-notes.md").write_text("notes")
    (base / "session-261111-0900-dated.md").write_text("dated")
    target = sf.run_edit(None, workdir=tmp_path, editor="ed", exec_fn=lambda *p: None)
    assert target.name == "session-261111-0900-dated.md"


def test_edit_ranks_bare_no_slug_file_by_date_prefix(tmp_path):
    base = tmp_path / ".toas"
    base.mkdir()
    (base / "session-261111-0900-slug.md").write_text("older slug")
    (base / "session-261111-1100.md").write_text("newer bare")
    target = sf.run_edit(None, workdir=tmp_path, editor="ed", exec_fn=lambda *p: None)
    assert target.name == "session-261111-1100.md"


def test_edit_preserves_spaces_and_hyphen_on_posix(tmp_path, monkeypatch):
    workdir = tmp_path / "OneDrive - WithASpace"
    session = workdir / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("hi")

    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        sf,
        "os",
        SimpleNamespace(name="posix", execvp=lambda prog, args: calls.append((prog, list(args)))),
    )

    sf.run_edit(None, workdir=workdir, editor="vim")
    assert len(calls) == 1
    prog, argv = calls[0]
    assert prog == "vim"
    assert argv[0] == "vim"
    assert argv[1] == "--cmd"
    assert argv[3] == "-c"
    assert "runtimepath^=" in argv[2]
    assert "g:toas_cmd =" in argv[2]
    assert "get(g:, 'toas_plugin_path', '')" in argv[4]
    assert argv[-1] == str(session)


def test_edit_uses_subprocess_run_on_windows_for_space_paths(tmp_path, monkeypatch):
    workdir = tmp_path / "OneDrive - WithASpace"
    session = workdir / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("hi")

    calls: list[tuple[list[str], bool]] = []

    class _Done:
        returncode = 3

    def _fake_run(args, *, check=False):
        calls.append((list(args), check))
        return _Done()

    fake_vim_dir = Path("/fake/toas/vim")
    monkeypatch.setattr(sf, "_bundled_vim_dir", lambda: fake_vim_dir)
    monkeypatch.setattr(sf, "_invoking_toas_cmd", lambda: ["toas"])
    monkeypatch.setattr(sf.os, "name", "nt")
    monkeypatch.setattr(
        sf.shutil, "which", lambda prog: r"C:\Vim\vim.exe" if prog == "vim" else None
    )
    monkeypatch.setattr(sf.subprocess, "run", _fake_run)

    with pytest.raises(SystemExit) as exc:
        sf.run_edit(None, workdir=workdir, editor="vim")

    assert exc.value.code == 3
    assert len(calls) == 1
    argv, check = calls[0]
    assert check is False
    assert argv[0] == r"C:\Vim\vim.exe"
    assert argv[1] == "--cmd"
    assert argv[3] == "-c"
    assert argv[-1] == str(session)


@pytest.mark.parametrize("editor", ["nano", "ed"])
def test_edit_does_not_inject_vim_args_for_non_vim_editors(tmp_path, editor):
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("hi")
    calls, exec_fn = _captured_exec()

    sf.run_edit(None, workdir=tmp_path, editor=editor, exec_fn=exec_fn)
    assert calls == [(editor, [editor, str(session)])]


def test_edit_skips_vim_injection_when_bundled_plugin_missing(tmp_path, monkeypatch):
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("hi")
    calls, exec_fn = _captured_exec()
    monkeypatch.setattr(sf, "_bundled_vim_dir", lambda: None)

    sf.run_edit(None, workdir=tmp_path, editor="vim", exec_fn=exec_fn)
    assert calls == [("vim", ["vim", str(session)])]


def test_bundled_vim_dir_falls_back_to_wheel_data_files_and_none(tmp_path, monkeypatch):
    fake_pkg_file = tmp_path / "site-packages" / "toas" / "cli_session_files.py"
    fake_pkg_file.parent.mkdir(parents=True)
    fake_pkg_file.write_text("")
    fake_prefix = tmp_path / "venv"
    monkeypatch.setattr(sf, "__file__", str(fake_pkg_file))
    monkeypatch.setattr(sf.sys, "prefix", str(fake_prefix))

    assert sf._bundled_vim_dir() is None

    wheel_plugin = fake_prefix / "share" / "toas" / "vim" / "plugin" / "toas.vim"
    wheel_plugin.parent.mkdir(parents=True)
    wheel_plugin.write_text("")
    assert sf._bundled_vim_dir() == fake_prefix / "share" / "toas" / "vim"


@pytest.mark.parametrize(
    ("prog", "expected"),
    [
        ("vim", True),
        ("gvim", True),
        ("nvim", True),
        ("vimr", True),
        (r"C:\Vim\vim.exe", True),
        (r"C:\Windows\vim.bat", True),
        (r"C:\Windows\vim.cmd", True),
        (r"C:\Neovim\bin\nvim.exe", True),
        ("/usr/local/bin/vim", True),
        ("/opt/homebrew/bin/nvim", True),
        ("/opt/homebrew/bin/vimr", True),
        ("vimdiff", False),
    ],
)
def test_is_vim_editor(prog, expected):
    assert sf._is_vim_editor(prog) is expected


@pytest.mark.parametrize(
    ("editor", "expected_prefix"),
    [
        ("vimr", ["vimr", "--nvim", "--cur-env"]),
        ("vimr --wait", ["vimr", "--wait", "--nvim", "--cur-env"]),
        ("vimr --nvim --cur-env", ["vimr", "--nvim", "--cur-env"]),
        ("vimr -n", ["vimr", "-n", "--nvim"]),
    ],
)
def test_edit_vimr_injects_nvim_and_cur_env_before_vim_args(tmp_path, editor, expected_prefix):
    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("hi")
    calls, exec_fn = _captured_exec()

    sf.run_edit(None, workdir=tmp_path, editor=editor, exec_fn=exec_fn)
    assert len(calls) == 1
    prog, argv = calls[0]
    assert prog == "vimr"
    assert argv[: len(expected_prefix)] == expected_prefix
    rest = argv[len(expected_prefix) :]
    assert rest[0] == "--cmd"
    assert rest[2] == "-c"
    assert "runtimepath^=" in rest[1]
    assert "g:toas_cmd =" in rest[1]
    assert rest[-1] == str(session)


def test_invoking_toas_cmd_prefers_toas_executable_and_falls_back_to_python_m(
    tmp_path, monkeypatch
):
    fake_toas = tmp_path / "toas"
    fake_toas.write_text("#!/bin/sh\n")
    monkeypatch.setattr(sf.shutil, "which", lambda prog: None)
    monkeypatch.setattr(sf.sys, "argv", [str(fake_toas)])
    assert sf._invoking_toas_cmd() == [str(fake_toas.resolve())]

    monkeypatch.setattr(sf.sys, "argv", [sys.executable])
    assert sf._invoking_toas_cmd() == [sys.executable, "-m", "toas.cli"]


@pytest.mark.parametrize("editor_name", ["vim", "nvim"])
def test_vim_launch_loads_invoking_plugin_and_force_reloads_over_preloaded_plugin(
    tmp_path, editor_name
):
    override = os.environ.get("TOAS_TEST_VIM_BIN", "") if editor_name == "vim" else ""
    editor_bin = (
        (shutil.which(override) or override)
        if override
        else shutil.which(f"{editor_name}.exe" if os.name == "nt" else editor_name)
    )
    if editor_bin is None:
        pytest.skip(f"{editor_name} not available")

    wrong_rtp = tmp_path / "wrong-vim"
    wrong_plugin = wrong_rtp / "plugin" / "toas.vim"
    wrong_plugin.parent.mkdir(parents=True)
    wrong_plugin.write_text(
        "let g:loaded_toas_plugin = 1\n"
        "let g:toas_plugin_path = expand('<sfile>:p')\n"
        "let g:wrong_plugin_was_loaded = 1\n",
        encoding="utf-8",
    )
    vimrc = tmp_path / "vimrc"
    vimrc.write_text(
        f"execute 'set runtimepath^=' . fnameescape({sf._vim_quote(wrong_rtp.as_posix())})\n",
        encoding="utf-8",
    )

    session = tmp_path / ".toas" / "session.md"
    session.parent.mkdir(parents=True)
    session.write_text("# Test\n", encoding="utf-8")
    out_file = tmp_path / "probe.txt"

    calls, exec_fn = _captured_exec()
    headless_flags = (
        ["-u", str(vimrc), "-n", "--headless"]
        if editor_name == "nvim"
        else ["-Nu", str(vimrc), "-n", "-es"]
    )
    sf.run_edit(
        None, workdir=tmp_path, editor=shlex.join([editor_bin, *headless_flags]), exec_fn=exec_fn
    )
    _, argv = calls[0]

    expected_plugin = (
        Path(__file__).resolve().parents[1] / "vim" / "plugin" / "toas.vim"
    ).resolve()
    probe_cmd = (
        f"call writefile(["
        f"resolve(get(g:, 'toas_plugin_path', '')), "
        f"string(get(g:, 'toas_cmd', [])), "
        f"string(exists(':ToasStep')), "
        f"string(get(g:, 'wrong_plugin_was_loaded', 0))"
        f"], {sf._vim_quote(out_file.as_posix())}) | qa!"
    )
    argv = [*argv[:-1], "-c", probe_cmd, argv[-1]]
    result = subprocess.run(
        argv,
        check=False,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr

    lines = out_file.read_text(encoding="utf-8").splitlines()
    assert Path(lines[0]).resolve() == expected_plugin
    assert "toas.cli" in lines[1] or "toas" in lines[1]
    assert lines[2] == "2"  # :ToasStep command exists
    assert lines[3] == "1"  # wrong plugin really did load first, proving force-reload ran
