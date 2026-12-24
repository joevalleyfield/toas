from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from toas.runtime.environment_policy import active_environment_overrides
from toas.tools_cluster.powershell_ops import (
    default_powershell_runtime,
    run_powershell_script,
    validate_powershell_script_args,
)


def _workspace(tmp_path: Path):
    return lambda path: tmp_path / path if not Path(path).is_absolute() else Path(path)


def test_powershell_script_stages_content_addressed_scratch_artifact(tmp_path: Path):
    result = run_powershell_script(
        {"script": 'print("Hi Mom!")', "runtime": [sys.executable]},
        workspace_path_fn=_workspace(tmp_path),
        runtime_source="configured",
    )

    artifact = Path(result["script_path"])
    assert result["tool_name"] == "powershell_script"
    assert result["ok"] is True
    assert result["runtime_source"] == "configured"
    assert "Hi Mom!" in result["stdout"]
    assert result["artifact_id"].startswith("sc_")
    assert artifact.parent == tmp_path / ".toas" / "scratch"
    assert artifact.suffix == ".ps1"
    assert artifact.exists()
    assert list(tmp_path.glob("*.ps1")) == []


def test_powershell_script_executes_staged_repo_path(tmp_path: Path):
    target = tmp_path / "script.ps1"
    target.write_text("print('from-file')", encoding="utf-8")

    result = run_powershell_script(
        {"path": "script.ps1", "runtime": [sys.executable]},
        workspace_path_fn=_workspace(tmp_path),
    )

    assert result["ok"] is True
    assert "from-file" in result["stdout"]
    assert result["script_path"] == str(target)
    assert "artifact_id" not in result


def test_powershell_script_receives_process_environment_overlay(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TOAS_ENV_TEST", "host-value")
    with active_environment_overrides({"TOAS_ENV_TEST": "transcript-value"}):
        result = run_powershell_script(
            {
                "script": "import os; print(os.environ['TOAS_ENV_TEST'])",
                "runtime": [sys.executable],
            },
            workspace_path_fn=_workspace(tmp_path),
        )

    assert result["stdout"].strip() == "transcript-value"


def test_powershell_script_reports_missing_runtime(tmp_path: Path):
    with pytest.raises(
        RuntimeError, match="tool powershell_script runtime not found: missing-pwsh"
    ):
        run_powershell_script(
            {"script": "print(1)", "runtime": ["missing-pwsh"]},
            workspace_path_fn=_workspace(tmp_path),
        )


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({}, "script or path is required"),
        ({"script": "x", "path": "a.ps1"}, "specify either script or path, not both"),
        ({"script": 1}, "script must be a non-empty string"),
        ({"path": ""}, "path must be a non-empty string"),
        ({"script": "x", "cwd": 1}, "cwd must be a string"),
        ({"script": "x", "timeout_s": 0}, "timeout_s must be a positive int"),
        ({"script": "x", "runtime": []}, "runtime must be a non-empty list[str]"),
        ({"script": "x", "input": 123}, "input must be a string"),
    ],
)
def test_validate_powershell_script_rejects_invalid_arguments(tmp_path: Path, args, message):
    with pytest.raises(RuntimeError, match=re.escape(message)):
        validate_powershell_script_args(args, workspace_path_fn=_workspace(tmp_path))


def test_validate_powershell_script_rejects_workspace_and_path_errors(tmp_path: Path):
    with pytest.raises(RuntimeError, match="disallows cwd outside workspace"):
        validate_powershell_script_args(
            {"script": "x", "cwd": "."},
            workspace_path_fn=lambda _path: (_ for _ in ()).throw(RuntimeError("outside")),
        )
    with pytest.raises(RuntimeError, match="requires cwd to be a directory"):
        validate_powershell_script_args(
            {"script": "x", "cwd": "missing"}, workspace_path_fn=_workspace(tmp_path)
        )
    with pytest.raises(RuntimeError, match="requires path to be an existing file"):
        validate_powershell_script_args(
            {"path": "missing/script.ps1"}, workspace_path_fn=_workspace(tmp_path)
        )


def test_powershell_script_stdin_input(tmp_path: Path):
    result = run_powershell_script(
        {
            "script": "import sys; print('PWSH_IN:' + sys.stdin.read().strip())",
            "runtime": [sys.executable],
            "input": "test_pwsh_input",
        },
        workspace_path_fn=_workspace(tmp_path),
    )
    assert result["ok"] is True
    assert "PWSH_IN:test_pwsh_input" in result["stdout"]


@pytest.mark.parametrize(
    ("platform", "available", "expected"),
    [
        ("win32", {"pwsh", "powershell"}, ["pwsh"]),
        ("win32", {"powershell"}, ["powershell"]),
        ("win32", set(), ["pwsh"]),
        ("linux", {"powershell"}, ["pwsh"]),
        ("darwin", {"pwsh"}, ["pwsh"]),
    ],
)
def test_default_powershell_runtime_prefers_pwsh_and_falls_back_on_windows(
    monkeypatch, platform: str, available: set[str], expected: list[str]
):
    monkeypatch.setattr("toas.tools_cluster.powershell_ops.sys.platform", platform)
    monkeypatch.setattr(
        "toas.tools_cluster.powershell_ops.shutil.which",
        lambda name: f"/bin/{name}" if name in available else None,
    )
    assert default_powershell_runtime() == expected


@pytest.mark.parametrize(
    ("runtime", "expected"),
    [
        (["pwsh"], ["pwsh", "-File"]),
        (["powershell"], ["powershell", "-File"]),
        (
            [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"],
            [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-File"],
        ),
        (
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"],
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"],
        ),
        (["powershell", "-NoProfile", "-File"], ["powershell", "-NoProfile", "-File"]),
        (["powershell", "-Command"], ["powershell", "-Command"]),
        (["pwsh", "-f"], ["pwsh", "-f"]),
        ([sys.executable], [sys.executable]),
    ],
)
def test_validate_powershell_script_normalizes_file_flag_for_powershell_runtimes(
    tmp_path: Path, runtime: list[str], expected: list[str]
):
    req = validate_powershell_script_args(
        {"script": "Write-Output 1", "runtime": runtime},
        workspace_path_fn=_workspace(tmp_path),
    )
    assert req.runtime == expected


def test_powershell_script_passes_file_flag_before_spaced_scratch_path(tmp_path: Path, monkeypatch):
    spaced_dir = tmp_path / "dir with spaces"
    spaced_dir.mkdir()
    captured: list[list[str]] = []

    def fake_run_subprocess(launch, **kwargs):
        captured.append(list(launch))
        return {
            "ok": True,
            "exit_code": 0,
            "stdout": "ok\n",
            "stderr": "",
            "argv": list(launch),
            "content": "exit=0\nstdout:\nok\n",
        }

    monkeypatch.setattr("toas.tools_cluster.script_artifact.run_subprocess", fake_run_subprocess)
    result = run_powershell_script(
        {"script": "Write-Output ok", "runtime": ["powershell"]},
        workspace_path_fn=_workspace(spaced_dir),
    )
    assert result["ok"] is True
    assert captured == [["powershell", "-File", result["script_path"]]]
    assert "dir with spaces" in result["script_path"]
