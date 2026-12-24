from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from toas.tools_cluster.basic_ops import (
    _existing_file_overwrite_is_safe,
    _git_head_captures_current_file_text,
    _jj_captures_current_file_text,
    collect_python_structure,
    run_echo_block,
    run_find,
    run_get_structure,
    run_read_file,
    run_search,
    run_write_file,
)


def test_run_write_read_and_echo_block(tmp_path):
    with pytest.raises(RuntimeError, match="path must be a non-empty string"):
        run_write_file(
            {"path": "", "content": "x"}, workspace_path_fn=lambda p: (tmp_path / p).resolve()
        )

    result = run_write_file(
        {"path": "a/b.txt", "content": "hello\n"},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert result["ok"] is True
    out = run_read_file({"path": "a/b.txt"}, workspace_path_fn=lambda p: (tmp_path / p).resolve())
    assert out["content"] == "hello\n"
    assert out["display_content"] == "hello\n"
    ranged = run_read_file(
        {"path": "a/b.txt", "start_line": 1, "end_line": 1},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert ranged["content"] == "hello\n"
    assert ranged["display_content"] == "hello\n"
    assert ranged["summary"] == "a/b.txt:1-1"

    echo = run_echo_block({"block": "x\n  y\n"})
    assert echo["line_count"] == 2
    assert echo["leading_spaces"] == [0, 2]

    with pytest.raises(RuntimeError, match="content must be a string"):
        run_write_file(
            {"path": "x.txt", "content": 1}, workspace_path_fn=lambda p: (tmp_path / p).resolve()
        )

    with pytest.raises(RuntimeError, match="block must be a string"):
        run_echo_block({"block": 1})


def test_run_write_file_append_existing_file(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("hello\n", encoding="utf-8")

    result = run_write_file(
        {"path": "a.txt", "content": "world\n", "append": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )

    assert result["mode"] == "append"
    assert path.read_text(encoding="utf-8") == "hello\nworld\n"


def test_run_write_file_append_creates_missing_file(tmp_path):
    result = run_write_file(
        {"path": "a.txt", "content": "hello\n", "append": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )

    assert result["mode"] == "append"
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "hello\n"


def test_run_write_file_force_overwrites_uncaptured_existing_file(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("hello\n", encoding="utf-8")

    result = run_write_file(
        {"path": "a.txt", "content": "bye\n", "force": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )

    assert result["mode"] == "force_overwrite"
    assert path.read_text(encoding="utf-8") == "bye\n"


def test_run_write_file_refuses_uncaptured_existing_file_without_force(tmp_path):
    path = tmp_path / "a.txt"
    path.write_text("hello\n", encoding="utf-8")

    with pytest.raises(
        RuntimeError, match="refused to overwrite existing file not captured in repository history"
    ):
        run_write_file(
            {"path": "a.txt", "content": "bye\n"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )


@pytest.mark.parametrize("captured", [b"hello\n", b"hello\r\n"], ids=["lf", "crlf"])
def test_run_write_file_accepts_safe_overwrite_when_jj_captures_current_content(
    tmp_path, monkeypatch, captured
):
    path = tmp_path / "a.txt"
    path.write_bytes(captured)

    class _Completed:
        returncode = 0
        stdout = captured

    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run", lambda *args, **kwargs: _Completed()
    )

    result = run_write_file(
        {"path": "a.txt", "content": "bye\n"},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        workspace_root=tmp_path,
    )

    assert result["mode"] == "safe_overwrite"
    assert path.read_text(encoding="utf-8") == "bye\n"


@pytest.mark.parametrize("captured", [b"hello\n", b"hello\r\n"], ids=["lf", "crlf"])
def test_run_write_file_accepts_safe_overwrite_when_git_head_captures_current_content(
    tmp_path, monkeypatch, captured
):
    path = tmp_path / "a.txt"
    path.write_bytes(captured)

    def fake_run(argv, **_kwargs):
        class _Completed:
            def __init__(self, returncode, stdout):
                self.returncode = returncode
                self.stdout = stdout

        if argv[:3] == ["jj", "file", "show"]:
            return _Completed(1, b"")
        if argv[:2] == ["git", "show"]:
            return _Completed(0, captured)
        raise AssertionError(argv)

    monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", fake_run)

    result = run_write_file(
        {"path": "a.txt", "content": "bye\n"},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        workspace_root=tmp_path,
    )

    assert result["mode"] == "safe_overwrite"
    assert path.read_text(encoding="utf-8") == "bye\n"


def test_overwrite_history_checks_fail_closed_for_out_of_root_or_missing_tools(
    tmp_path, monkeypatch
):
    path = tmp_path / "a.txt"
    path.write_text("hello\n", encoding="utf-8")
    outside_root = tmp_path / "workspace"
    outside_root.mkdir()

    assert _jj_captures_current_file_text(path=path, workspace_root=outside_root) is False
    assert _git_head_captures_current_file_text(path=path, workspace_root=outside_root) is False

    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *args, **kwargs: type("Completed", (), {"returncode": 1, "stdout": b""})(),
    )
    assert _git_head_captures_current_file_text(path=path, workspace_root=tmp_path) is False

    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError()),
    )
    assert _existing_file_overwrite_is_safe(path=path, workspace_root=tmp_path) is False


def test_run_write_file_refuses_newline_only_difference_from_repository(tmp_path, monkeypatch):
    path = tmp_path / "a.txt"
    path.write_bytes(b"hello\r\n")
    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *args, **kwargs: type("Completed", (), {"returncode": 0, "stdout": b"hello\n"})(),
    )
    with pytest.raises(RuntimeError, match="refused to overwrite"):
        run_write_file(
            {"path": "a.txt", "content": "bye\n"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
            workspace_root=tmp_path,
        )
    assert path.read_bytes() == b"hello\r\n"


def test_run_write_file_rejects_directory_target(tmp_path):
    (tmp_path / "dir").mkdir()

    with pytest.raises(RuntimeError, match="requires a file path"):
        run_write_file(
            {"path": "dir", "content": "x"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )


def test_run_write_file_rejects_invalid_force_append_args(tmp_path):
    with pytest.raises(RuntimeError, match="force must be a bool"):
        run_write_file(
            {"path": "a.txt", "content": "x", "force": "yes"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="append must be a bool"):
        run_write_file(
            {"path": "a.txt", "content": "x", "append": "yes"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="force and append cannot both be true"):
        run_write_file(
            {"path": "a.txt", "content": "x", "force": True, "append": True},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )


def test_run_write_file_auto_preserves_existing_crlf(tmp_path):
    path = tmp_path / "a" / "b.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("hello\r\n", encoding="utf-8", newline="")

    result = run_write_file(
        {"path": "a/b.txt", "content": "bye\n", "force": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )

    assert result["newline_style"] == "crlf"
    with path.open("r", encoding="utf-8", newline="") as handle:
        assert handle.read() == "bye\r\n"


def test_run_write_file_explicit_lf_overrides_existing_crlf(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("hello\r\n", encoding="utf-8", newline="")

    result = run_write_file(
        {"path": "x.txt", "content": "bye\n", "force": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        newline_style_policy="lf",
    )

    assert result["newline_style"] == "lf"
    with path.open("r", encoding="utf-8", newline="") as handle:
        assert handle.read() == "bye\n"


def test_run_read_file_errors(tmp_path):
    with pytest.raises(RuntimeError, match="path must be a non-empty string"):
        run_read_file({"path": ""}, workspace_path_fn=lambda p: (tmp_path / p).resolve())
    with pytest.raises(RuntimeError, match="unknown argument.*number_lines"):
        run_read_file(
            {"path": "missing.txt", "number_lines": True},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="show_line_numbers must be a bool"):
        run_read_file(
            {"path": "missing.txt", "show_line_numbers": "yes"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="start_line must be a positive int"):
        run_read_file(
            {"path": "missing.txt", "start_line": "bad"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="end_line must be a positive int"):
        run_read_file(
            {"path": "missing.txt", "end_line": "bad"},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="requires a file"):
        run_read_file({"path": "missing.txt"}, workspace_path_fn=lambda p: (tmp_path / p).resolve())
    with pytest.raises(RuntimeError, match="start_line must be a positive int"):
        run_read_file(
            {"path": "missing.txt", "start_line": 0},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="end_line must be a positive int"):
        run_read_file(
            {"path": "missing.txt", "end_line": 0},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )
    with pytest.raises(RuntimeError, match="end_line must be >= start_line"):
        run_read_file(
            {"path": "missing.txt", "start_line": 2, "end_line": 1},
            workspace_path_fn=lambda p: (tmp_path / p).resolve(),
        )


def test_run_read_file_line_window(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    out = run_read_file(
        {"path": "x.txt", "start_line": 2, "end_line": 3},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert out["content"] == "beta\ngamma\n"
    assert out["summary"] == "x.txt:2-3"


def test_run_read_file_ranged_and_numbered_output_preserve_raw_content(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    out = run_read_file(
        {"path": "x.txt", "start_line": 2, "end_line": 3, "show_line_numbers": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )

    assert out["content"] == "beta\ngamma\n"
    assert out["display_content"] == "   2: beta\n   3: gamma\n"
    assert out["show_line_numbers"] is True

    short = run_read_file(
        {"path": "x.txt", "start_line": 2, "end_line": 20, "show_line_numbers": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert short["content"] == "beta\ngamma\n"
    assert short["display_content"] == "   2: beta\n   3: gamma\n"
    assert short["summary"] == "x.txt:2-3"

    beyond_end = run_read_file(
        {"path": "x.txt", "end_line": 4},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert beyond_end["ok"] is True
    assert beyond_end["content"] == "alpha\nbeta\ngamma\n"
    assert beyond_end["summary"] == "x.txt:1-3"

    beyond_start = run_read_file(
        {"path": "x.txt", "start_line": 4},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert beyond_start["ok"] is True
    assert beyond_start["content"] == ""
    assert beyond_start["display_content"] == ""
    assert beyond_start["summary"] == "x.txt:4 (0 lines; file has 3 lines)"

    beyond_start_and_end = run_read_file(
        {"path": "x.txt", "start_line": 4, "end_line": 10},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert beyond_start_and_end["ok"] is True
    assert beyond_start_and_end["content"] == ""
    assert beyond_start_and_end["summary"] == "x.txt:4-10 (0 lines; file has 3 lines)"

    empty_file = tmp_path / "empty.txt"
    empty_file.write_text("", encoding="utf-8")
    empty_out = run_read_file(
        {"path": "empty.txt"},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert empty_out["ok"] is True
    assert empty_out["content"] == ""
    assert empty_out["summary"] == "empty.txt"

    empty_ranged = run_read_file(
        {"path": "empty.txt", "start_line": 1, "end_line": 5},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert empty_ranged["ok"] is True
    assert empty_ranged["content"] == ""
    assert empty_ranged["summary"] == "empty.txt:1-5 (0 lines; file has 0 lines)"


def test_run_read_file_line_start_end_aliases_and_scratch_path(tmp_path):
    scratch_dir = tmp_path / ".toas" / "scratch"
    scratch_dir.mkdir(parents=True)
    scratch_file = scratch_dir / "ib_abc123.txt"
    lines = [f"line {i}" for i in range(1, 101)]
    scratch_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    out = run_read_file(
        {
            "path": ".toas/scratch/ib_abc123.txt",
            "line_start": 31,
            "line_end": 60,
        },
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert out["ok"] is True
    assert out["summary"] == ".toas/scratch/ib_abc123.txt:31-60"
    assert out["content"].startswith("line 31\n")
    assert out["content"].endswith("line 60\n")
    assert len(out["content"].splitlines()) == 30


def test_run_read_file_normalizes_crlf_and_double_cr(tmp_path):
    path = tmp_path / "mixed.txt"
    # Simulate a file with \r\r\n and \r\n
    path.write_bytes(b"line 1\r\r\nline 2\r\nline 3\n")

    out = run_read_file(
        {"path": "mixed.txt", "show_line_numbers": True},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert out["ok"] is True
    assert out["content"] == "line 1\nline 2\nline 3\n"
    assert out["display_content"] == "   1: line 1\n   2: line 2\n   3: line 3\n"
    assert out["summary"] == "mixed.txt"


def test_run_read_file_spill_arguments(tmp_path):
    path = tmp_path / "sample.txt"
    path.write_text("hello world\n", encoding="utf-8")

    out = run_read_file(
        {"path": "sample.txt", "threshold_lines": 120, "spill_mode": "tail"},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert out["ok"] is True
    assert out["threshold_lines"] == 120
    assert out["spill_mode"] == "tail"

    out_dense = run_read_file(
        {"path": "sample.txt", "spill": "head@80"},
        workspace_path_fn=lambda p: (tmp_path / p).resolve(),
    )
    assert out_dense["ok"] is True
    assert out_dense["threshold_lines"] == 80
    assert out_dense["spill_mode"] == "head"


def test_run_search_validates_and_runs(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\nbeta\n", encoding="utf-8")
    out = run_search(
        {"query": "alpha", "path": str(path), "regex": False, "limit": 10},
        workspace_path_fn=lambda p: Path(p),
    )
    assert out["ok"] is True
    assert out["matches"]

    with pytest.raises(RuntimeError, match="query must be a non-empty string"):
        run_search({"query": "", "path": str(path)}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="limit must be a positive int"):
        run_search(
            {"query": "a", "path": str(path), "limit": 0}, workspace_path_fn=lambda p: Path(p)
        )
    with pytest.raises(RuntimeError, match="limit must be a positive int"):
        run_search(
            {"query": "a", "path": str(path), "limit": False}, workspace_path_fn=lambda p: Path(p)
        )
    with pytest.raises(RuntimeError, match="path must be a string"):
        run_search({"query": "a", "path": 1}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="path must be a string"):
        run_search({"query": "a", "path": []}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="path must be a string"):
        run_search({"query": "a", "path": [""]}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="regex must be a bool"):
        run_search(
            {"query": "a", "path": str(path), "regex": "no"}, workspace_path_fn=lambda p: Path(p)
        )


def test_run_search_accepts_space_separated_and_list_paths(tmp_path):
    dir_a = tmp_path / "src"
    dir_b = tmp_path / "tests"
    dir_space = tmp_path / "my dir"
    dir_a.mkdir()
    dir_b.mkdir()
    dir_space.mkdir()
    (dir_a / "a.txt").write_text("needle in src\n", encoding="utf-8")
    (dir_b / "b.txt").write_text("needle in tests\n", encoding="utf-8")
    (dir_space / "c.txt").write_text("needle in spaced dir\n", encoding="utf-8")

    resolve = lambda p: (tmp_path / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()

    space_out = run_search({"query": "needle", "path": "src tests"}, workspace_path_fn=resolve)
    assert space_out["ok"] is True
    assert space_out["paths"] == [str(dir_a.resolve()), str(dir_b.resolve())]
    assert len(space_out["matches"]) == 2
    assert any("a.txt:1:needle in src" in m for m in space_out["matches"])
    assert any("b.txt:1:needle in tests" in m for m in space_out["matches"])

    quoted_out = run_search(
        {"query": "needle", "path": '"my dir" tests'}, workspace_path_fn=resolve
    )
    assert quoted_out["ok"] is True
    assert quoted_out["paths"] == [str(dir_space.resolve()), str(dir_b.resolve())]
    assert any("c.txt:1:needle in spaced dir" in m for m in quoted_out["matches"])
    assert any("b.txt:1:needle in tests" in m for m in quoted_out["matches"])

    list_out = run_search({"query": "needle", "path": ["src", "my dir"]}, workspace_path_fn=resolve)
    assert list_out["ok"] is True
    assert list_out["paths"] == [str(dir_a.resolve()), str(dir_space.resolve())]
    assert len(list_out["matches"]) == 2

    # Existing single path with spaces must NOT be split.
    single_space = run_search({"query": "needle", "path": "my dir"}, workspace_path_fn=resolve)
    assert single_space["ok"] is True
    assert "paths" not in single_space
    assert len(single_space["matches"]) == 1
    assert "c.txt:1:needle in spaced dir" in single_space["matches"][0]


def test_run_search_fallback_supports_multiple_paths_and_unclosed_quote(monkeypatch, tmp_path):
    (tmp_path / "a.txt").write_text("needle\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("needle\n", encoding="utf-8")
    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("rg missing")),
    )
    resolve = lambda p: (tmp_path / p).resolve() if not Path(p).is_absolute() else Path(p).resolve()

    out = run_search({"query": "needle", "path": "a.txt b.txt"}, workspace_path_fn=resolve)
    assert out["ok"] is True
    assert len(out["matches"]) == 2
    assert out["paths"] == [
        str((tmp_path / "a.txt").resolve()),
        str((tmp_path / "b.txt").resolve()),
    ]

    # Unclosed quote falls back to single nonexistent path without crashing.
    bad_quote = run_search(
        {"query": "needle", "path": '"unclosed quote'}, workspace_path_fn=resolve
    )
    assert bad_quote["ok"] is True
    assert bad_quote["matches"] == []
    assert "paths" not in bad_quote


def test_run_search_regex_error_hint(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="query was treated as regex"):
        run_search(
            {"query": "[", "path": str(path), "regex": True},
            workspace_path_fn=lambda p: Path(p),
        )


def test_run_search_non_regex_subprocess_error(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")

    class _Done:
        returncode = 2
        stderr = "ripgrep boom"
        stdout = ""

    monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", lambda *a, **k: _Done())
    with pytest.raises(RuntimeError, match="tool search failed: ripgrep boom"):
        run_search(
            {"query": "a", "path": str(path), "regex": False}, workspace_path_fn=lambda p: Path(p)
        )


def test_run_search_passes_explicit_timeout_to_rg(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")
    seen = {}

    class _Done:
        returncode = 0
        stderr = ""
        stdout = "x.txt:1:alpha\n"

    def fake_run(argv, **kwargs):
        seen["argv"] = argv
        seen["kwargs"] = kwargs
        return _Done()

    monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", fake_run)
    out = run_search(
        {"query": "alpha", "path": str(path), "timeout_s": 17},
        workspace_path_fn=lambda p: Path(p),
    )

    assert out["matches"] == ["x.txt:1:alpha"]
    assert seen["kwargs"]["timeout"] == 17


def test_run_search_rejects_non_positive_timeout(tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="timeout_s must be a positive int"):
        run_search(
            {"query": "alpha", "path": str(path), "timeout_s": 0},
            workspace_path_fn=lambda p: Path(p),
        )


def test_run_search_returns_partial_matches_on_timeout(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")
    timeout = subprocess.TimeoutExpired(["rg"], 3, output=b"x.txt:1:alpha\n", stderr=b"slow\n")
    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(timeout),
    )

    out = run_search(
        {"query": "alpha", "path": str(path), "timeout_s": 3},
        workspace_path_fn=lambda p: Path(p),
    )

    assert out == {
        "tool_name": "search",
        "ok": False,
        "summary": "timed out after 3s (1 partial matches)",
        "error": "search timed out after 3s",
        "failure_kind": "timeout",
        "outcome": "indeterminate",
        "timed_out": True,
        "partial": True,
        "query": "alpha",
        "regex": False,
        "path": str(path),
        "matches": ["x.txt:1:alpha"],
        "stderr": "slow",
        "content": "x.txt:1:alpha",
    }


def test_run_search_treats_missing_subprocess_stdout_as_empty(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")

    class _Done:
        returncode = 0
        stderr = ""
        stdout = None

    monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", lambda *a, **k: _Done())
    out = run_search(
        {"query": "alpha", "path": str(path), "regex": False}, workspace_path_fn=lambda p: Path(p)
    )

    assert out["ok"] is True
    assert out["matches"] == []
    assert out["content"] == ""


def test_run_search_treats_missing_subprocess_stderr_as_generic_failure(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")

    class _Done:
        returncode = 2
        stderr = None
        stdout = ""

    monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", lambda *a, **k: _Done())
    with pytest.raises(RuntimeError, match="tool search failed: rg failed"):
        run_search(
            {"query": "alpha", "path": str(path), "regex": False},
            workspace_path_fn=lambda p: Path(p),
        )


def test_run_search_fallback_when_rg_missing(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\nbeta\nalpha2\n", encoding="utf-8")
    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("rg missing")),
    )
    out = run_search(
        {"query": "alpha", "path": str(path), "regex": False, "limit": 1},
        workspace_path_fn=lambda p: Path(p),
    )
    assert out["ok"] is True
    assert out["summary"] == "1 matches"
    assert len(out["matches"]) == 1

    unbounded = run_search(
        {"query": "alpha", "path": str(path), "regex": False, "limit": None},
        workspace_path_fn=lambda p: Path(p),
    )
    assert unbounded["ok"] is True
    assert len(unbounded["matches"]) == 2


def test_fallback_search_handles_nonexistent_path_and_read_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("rg missing")),
    )
    missing = run_search(
        {"query": "alpha", "path": str(tmp_path / "nope"), "regex": False},
        workspace_path_fn=lambda p: Path(p),
    )
    assert missing["matches"] == []

    bad = tmp_path / "bad.txt"
    bad.write_text("alpha\n", encoding="utf-8")
    original_read_text = Path.read_text
    monkeypatch.setattr(
        "pathlib.Path.read_text",
        lambda self, **kwargs: (
            (_ for _ in ()).throw(OSError("denied"))
            if self == bad
            else original_read_text(self, **kwargs)
        ),
    )
    out = run_search(
        {"query": "alpha", "path": str(tmp_path), "regex": False},
        workspace_path_fn=lambda p: Path(p),
    )
    assert out["matches"] == []


def test_run_search_fallback_regex_compile_error_hint_when_rg_missing(monkeypatch, tmp_path):
    path = tmp_path / "x.txt"
    path.write_text("alpha\n", encoding="utf-8")
    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("rg missing")),
    )
    with pytest.raises(RuntimeError, match="query was treated as regex"):
        run_search(
            {"query": "[", "path": str(path), "regex": True}, workspace_path_fn=lambda p: Path(p)
        )


def test_collect_and_run_get_structure(tmp_path):
    py = tmp_path / "m.py"
    py.write_text("""\nclass C:\n    pass\n\ndef f():\n    return 1\n""", encoding="utf-8")
    entries = collect_python_structure(py)
    assert {item["name"] for item in entries} >= {"C", "f"}

    single = run_get_structure({"path": str(py)}, workspace_path_fn=lambda p: Path(p))
    assert single["ok"] is True
    folder = run_get_structure({"path": str(tmp_path)}, workspace_path_fn=lambda p: Path(p))
    assert folder["ok"] is True

    txt = tmp_path / "a.txt"
    txt.write_text("x", encoding="utf-8")
    with pytest.raises(RuntimeError, match="only supports .py files"):
        run_get_structure({"path": str(txt)}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="requires a file or directory"):
        run_get_structure({"path": str(tmp_path / "missing")}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="path must be a non-empty string"):
        run_get_structure({"path": ""}, workspace_path_fn=lambda p: Path(p))


def test_get_structure_syntax_error_surfaces_file_path(tmp_path):
    sub = tmp_path / "nested"
    sub.mkdir()
    bad = sub / "broken.py"
    bad.write_text("def syntax_error(\n", encoding="utf-8")

    with pytest.raises(SyntaxError) as exc_info:
        run_get_structure({"path": str(tmp_path)}, workspace_path_fn=lambda p: Path(p))

    assert str(bad) in str(exc_info.value) or "nested/broken.py" in str(exc_info.value)


def test_get_structure_read_error_surfaces_file_path(tmp_path):
    sub = tmp_path / "nested"
    sub.mkdir()
    bad = sub / "binary.py"
    bad.write_bytes(b"\x80\x81\x82")

    with pytest.raises(RuntimeError, match=re.escape(f"failed reading {bad}")):
        run_get_structure({"path": str(tmp_path)}, workspace_path_fn=lambda p: Path(p))


def test_run_find_validates_and_filters(tmp_path):
    sub = tmp_path / "pkg"
    sub.mkdir()
    deep = sub / "deep"
    deep.mkdir()
    (tmp_path / "top.py").write_text("x", encoding="utf-8")
    (sub / "mod.py").write_text("x", encoding="utf-8")
    (sub / "notes.txt").write_text("x", encoding="utf-8")
    (deep / "leaf.py").write_text("x", encoding="utf-8")

    out_files = run_find(
        {"path": str(tmp_path), "pattern": "*.py"}, workspace_path_fn=lambda p: Path(p)
    )
    assert out_files["ok"] is True
    assert len(out_files["paths"]) == 3

    out_depth = run_find(
        {"path": str(tmp_path), "pattern": "*.py", "max_depth": 2},
        workspace_path_fn=lambda p: Path(p),
    )
    assert len(out_depth["paths"]) == 2

    out_dirs = run_find({"path": str(tmp_path), "kind": "dir"}, workspace_path_fn=lambda p: Path(p))
    assert len(out_dirs["paths"]) == 2
    assert out_dirs["kind"] == "dir"

    out_directory = run_find(
        {"path": str(tmp_path), "kind": "directory"}, workspace_path_fn=lambda p: Path(p)
    )
    assert out_directory == out_dirs

    out_any_depth = run_find(
        {"path": str(tmp_path), "kind": "any", "max_depth": 1, "limit": None},
        workspace_path_fn=lambda p: Path(p),
    )
    assert len(out_any_depth["paths"]) == 2

    with pytest.raises(RuntimeError, match="path must be a string"):
        run_find({"path": 1}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="pattern must be a non-empty string"):
        run_find({"pattern": ""}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="kind must be 'file', 'dir', or 'any'"):
        run_find({"kind": "symlink"}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="kind must be 'file', 'dir', or 'any'"):
        run_find({"kind": ["dir"]}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="limit must be a positive int"):
        run_find({"limit": 0}, workspace_path_fn=lambda p: Path(p))
    with pytest.raises(RuntimeError, match="max_depth must be a positive int"):
        run_find({"max_depth": True}, workspace_path_fn=lambda p: Path(p))


def test_run_find_timeout_and_error_and_fallback(monkeypatch, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    single = sub / "a.py"
    single.write_text("x", encoding="utf-8")

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="rg", timeout=1, output=b"a.py\n")

    monkeypatch.setattr("toas.tools_cluster.basic_ops.subprocess.run", raise_timeout)
    timed = run_find({"path": str(tmp_path), "timeout_s": 1}, workspace_path_fn=lambda p: Path(p))
    assert timed["ok"] is False
    assert timed["timed_out"] is True
    assert timed["paths"] == ["a.py"]

    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(
            args=a[0], returncode=2, stdout="", stderr="bad glob"
        ),
    )
    with pytest.raises(RuntimeError, match="tool find failed: bad glob"):
        run_find({"path": str(tmp_path)}, workspace_path_fn=lambda p: Path(p))

    monkeypatch.setattr(
        "toas.tools_cluster.basic_ops.subprocess.run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("rg missing")),
    )
    fallback_dir = run_find(
        {"path": str(tmp_path), "pattern": "sub/*.py"}, workspace_path_fn=lambda p: Path(p)
    )
    assert fallback_dir["paths"] == [str(single)]
    fallback_file = run_find(
        {"path": str(single), "pattern": "*.py"}, workspace_path_fn=lambda p: Path(p)
    )
    assert fallback_file["paths"] == [str(single)]
    fallback_missing = run_find(
        {"path": str(tmp_path / "missing")}, workspace_path_fn=lambda p: Path(p)
    )
    assert fallback_missing["paths"] == []
