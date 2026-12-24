from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from toas.tools_cluster.interpreter_ops import run_interpreter_script


def _workspace(tmp_path: Path):
    return lambda path: tmp_path / path if not Path(path).is_absolute() else Path(path)


def test_interpreter_script_stages_content_addressed_scratch_artifact(tmp_path: Path):
    result = run_interpreter_script(
        {"language": "bc", "script": 'print("Hi Mom!")', "runtime": [sys.executable]},
        workspace_path_fn=_workspace(tmp_path),
    )

    artifact = Path(result["script_path"])
    assert result["ok"] is True
    assert result["language"] == "bc"
    assert result["runtime"] == [sys.executable]
    assert result["artifact_id"].startswith("sc_")
    assert artifact.parent == tmp_path / ".toas" / "scratch"
    assert artifact.suffix == ".bc"
    assert artifact.exists()
    assert list(tmp_path.glob("*.bc")) == []


def test_interpreter_script_executes_staged_repo_path(tmp_path: Path):
    target = tmp_path / "calc.bc"
    target.write_text("print('from-file')", encoding="utf-8")

    result = run_interpreter_script(
        {
            "language": "bc",
            "path": "calc.bc",
            "runtime": [sys.executable],
        },
        workspace_path_fn=_workspace(tmp_path),
    )

    assert result["ok"] is True
    assert "from-file" in result["stdout"]
    assert result["script_path"] == str(target)
    assert "artifact_id" not in result


@pytest.mark.parametrize(
    "args",
    [
        {},
        {"language": "bc", "script": "x"},
        {"language": "bc", "script": "x", "runtime": []},
        {"language": "bc", "script": "x", "runtime": ["missing-runtime"]},
    ],
)
def test_interpreter_script_rejects_missing_or_invalid_runtime(tmp_path: Path, args):
    with pytest.raises(RuntimeError):
        run_interpreter_script(args, workspace_path_fn=_workspace(tmp_path))


def test_interpreter_script_preserves_nonzero_stderr(tmp_path: Path):
    result = run_interpreter_script(
        {
            "language": "bc",
            "script": "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)",
            "runtime": [sys.executable],
        },
        workspace_path_fn=_workspace(tmp_path),
    )

    assert result["ok"] is False
    assert result["exit_code"] == 3
    assert "out" in result["stdout"]
    assert "err" in result["stderr"]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"script": "x", "runtime": [sys.executable]}, "language must be a non-empty string"),
        ({"language": "bc", "runtime": [sys.executable]}, "script or path is required"),
        (
            {"language": "bc", "script": "x", "path": "a.bc", "runtime": [sys.executable]},
            "specify either script or path, not both",
        ),
        (
            {"language": "bc", "script": "x", "cwd": 1, "runtime": [sys.executable]},
            "cwd must be a string",
        ),
        (
            {"language": "bc", "script": "x", "timeout_s": 0, "runtime": [sys.executable]},
            "timeout_s must be a positive int",
        ),
        (
            {"language": "bc", "path": "", "runtime": [sys.executable]},
            "path must be a non-empty string",
        ),
        (
            {"language": "bc", "script": "x", "runtime": [sys.executable], "input": 123},
            "input must be a string",
        ),
    ],
)
def test_interpreter_script_rejects_invalid_arguments(tmp_path: Path, args, message):
    with pytest.raises(RuntimeError, match=re.escape(message)):
        run_interpreter_script(args, workspace_path_fn=_workspace(tmp_path))


def test_interpreter_script_sanitizes_punctuation_language_extension(tmp_path: Path):
    result = run_interpreter_script(
        {"language": "///", "script": "print('ok')", "runtime": [sys.executable]},
        workspace_path_fn=_workspace(tmp_path),
    )
    assert result["ok"] is True
    assert Path(result["script_path"]).suffix == ".txt"


def test_interpreter_script_stdin_input(tmp_path: Path):
    res = run_interpreter_script(
        {
            "language": "bc",
            "script": "import sys; print('INTERP_IN:' + sys.stdin.read().strip())",
            "runtime": [sys.executable],
            "input": "test_input",
        },
        workspace_path_fn=_workspace(tmp_path),
    )
    assert res["ok"] is True
    assert "INTERP_IN:test_input" in res["stdout"]
