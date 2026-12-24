from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from toas.tools_cluster.python_ops import run_python_script, validate_python_script_args


def _workspace(tmp_path: Path):
    return lambda path: tmp_path / path if not Path(path).is_absolute() else Path(path)


def test_run_python_script_stages_content_addressed_scratch_artifact(tmp_path: Path):
    first = run_python_script(
        {"script": 'print("Hi Mom!")', "cwd": ".", "timeout_s": 5},
        workspace_path_fn=_workspace(tmp_path),
    )
    second = run_python_script(
        {"script": 'print("Hi Mom!")', "cwd": ".", "timeout_s": 5},
        workspace_path_fn=_workspace(tmp_path),
    )

    artifact = Path(first["script_path"])
    assert first["tool_name"] == "python_script"
    assert first["ok"] is True
    assert "Hi Mom!" in first["stdout"]
    assert first["artifact_id"].startswith("sc_")
    assert artifact.parent == tmp_path / ".toas" / "scratch"
    assert artifact.name == f"{first['artifact_id']}.py"
    assert artifact.read_text(encoding="utf-8") == 'print("Hi Mom!")'
    assert second["script_path"] == first["script_path"]
    assert second["artifact_id"] == first["artifact_id"]
    assert list(tmp_path.glob("*.py")) == []


def test_run_python_script_prepends_cwd_to_pythonpath_for_scratch_runs(tmp_path: Path, monkeypatch):
    pkg_dir = tmp_path / "work"
    pkg_dir.mkdir()
    (pkg_dir / "local_helper.py").write_text("VALUE = 'from-cwd'\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "extra"))

    result = run_python_script(
        {"script": "import local_helper; print(local_helper.VALUE)", "cwd": "work"},
        workspace_path_fn=_workspace(tmp_path),
    )

    assert result["ok"] is True
    assert result["stdout"].strip() == "from-cwd"


def test_run_python_script_executes_staged_repo_path_without_mutating(tmp_path: Path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    target = scripts / "job.py"
    target.write_text("import os; print(os.getcwd())\n", encoding="utf-8")

    result = run_python_script(
        {"path": "scripts/job.py", "cwd": "work"},
        workspace_path_fn=_workspace(tmp_path),
    )

    assert result["ok"] is True
    assert Path(result["stdout"].strip()).resolve() == work.resolve()
    assert result["script_path"] == str(target)
    assert "artifact_id" not in result
    assert not (tmp_path / ".toas" / "scratch").exists()


def test_run_python_script_uses_explicit_runtime_and_records_source(tmp_path: Path):
    result = run_python_script(
        {"script": "print(1)", "runtime": [sys.executable]},
        workspace_path_fn=_workspace(tmp_path),
        runtime_source="configured",
    )

    assert result["ok"] is True
    assert result["argv"][0] == sys.executable
    assert result["runtime_source"] == "configured"


def test_run_python_script_reports_missing_explicit_runtime(tmp_path: Path):
    with pytest.raises(
        RuntimeError,
        match=re.escape("tool python_script runtime not found: definitely-not-a-python-runtime"),
    ):
        run_python_script(
            {"script": "print(1)", "runtime": ["definitely-not-a-python-runtime"]},
            workspace_path_fn=_workspace(tmp_path),
        )


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({}, "invalid arguments for tool python_script: script or path is required"),
        (
            {"script": "x", "path": "a.py"},
            "invalid arguments for tool python_script: specify either script or path, not both",
        ),
        (
            {"script": 1},
            "invalid arguments for tool python_script: script must be a non-empty string",
        ),
        ({"path": ""}, "invalid arguments for tool python_script: path must be a non-empty string"),
        (
            {"script": "x", "cwd": 1},
            "invalid arguments for tool python_script: cwd must be a string",
        ),
        (
            {"script": "x", "timeout_s": 0},
            "invalid arguments for tool python_script: timeout_s must be a positive int",
        ),
        (
            {"script": "x", "runtime": []},
            "invalid arguments for tool python_script: runtime must be a non-empty list[str]",
        ),
        (
            {"script": "x", "input": 123},
            "invalid arguments for tool python_script: input must be a string",
        ),
    ],
)
def test_validate_python_script_rejects_invalid_argument_shapes(tmp_path: Path, args, message):
    with pytest.raises(RuntimeError, match=re.escape(message)):
        validate_python_script_args(args, workspace_path_fn=_workspace(tmp_path))


def test_validate_python_script_rejects_workspace_and_path_errors(tmp_path: Path):
    empty = tmp_path / "empty.py"
    empty.write_text("   \n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="tool python_script disallows cwd outside workspace"):
        validate_python_script_args(
            {"script": "x", "cwd": "."},
            workspace_path_fn=lambda _path: (_ for _ in ()).throw(RuntimeError("outside")),
        )
    with pytest.raises(RuntimeError, match="tool python_script requires cwd to be a directory"):
        validate_python_script_args(
            {"script": "print(1)", "cwd": "missing"},
            workspace_path_fn=_workspace(tmp_path),
        )
    with pytest.raises(
        RuntimeError, match="tool python_script requires path to be an existing file: missing.py"
    ):
        validate_python_script_args(
            {"path": "missing.py"},
            workspace_path_fn=_workspace(tmp_path),
        )
    with pytest.raises(
        RuntimeError,
        match="invalid arguments for tool python_script: script must be a non-empty string",
    ):
        validate_python_script_args(
            {"path": "empty.py"},
            workspace_path_fn=_workspace(tmp_path),
        )

    def reject_non_cwd(path):
        if path == ".":
            return tmp_path
        raise RuntimeError("outside")

    with pytest.raises(RuntimeError, match="tool python_script disallows path outside workspace"):
        validate_python_script_args({"path": "script.py"}, workspace_path_fn=reject_non_cwd)
    with pytest.raises(
        RuntimeError, match="tool python_script disallows scratch path outside workspace"
    ):
        validate_python_script_args({"script": "x"}, workspace_path_fn=reject_non_cwd)


def test_python_script_stdin_input(tmp_path: Path):
    result = run_python_script(
        {
            "script": "import sys\nprint('IN:' + sys.stdin.read().strip())",
            "input": "payload123",
        },
        workspace_path_fn=_workspace(tmp_path),
    )
    assert result["ok"] is True
    assert "IN:payload123" in result["stdout"]
