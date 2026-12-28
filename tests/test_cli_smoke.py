import os
import subprocess
import sys
from pathlib import Path

import pytest

from toas import cli
from toas.acceptance_harness import load_workspace_config, materialize_workspace


def run_cli(cwd: Path, argv: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    project_root = Path(__file__).resolve().parents[1]
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(project_root / "src"), env.get("PYTHONPATH", "")])
    )
    return subprocess.run(
        [sys.executable, "-m", "toas", *argv],
        cwd=cwd,
        capture_output=True,
        text=True,
        env=env,
    )


def _run_cli_in_process(monkeypatch: pytest.MonkeyPatch, cwd: Path, argv: list[str]) -> int:
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("TOAS_RPC_MODE", "off")
    monkeypatch.setattr(sys, "argv", ["toas", *argv])
    try:
        cli.main()
        return 0
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


@pytest.fixture(scope="module")
def smoke_workspace(tmp_path_factory):
    repo = tmp_path_factory.mktemp("smoke") / "smoke_repo"
    materialize_workspace(target_dir=repo, cfg=load_workspace_config())
    (repo / ".toas").mkdir(exist_ok=True)
    (repo / ".toas" / "events.jsonl").write_text("")
    (repo / ".toas" / "session.md").write_text("")
    return repo


def test_cli_heads_smoke(smoke_workspace, monkeypatch):
    assert _run_cli_in_process(monkeypatch, smoke_workspace, ["heads"]) == 0


def test_cli_history_smoke(smoke_workspace, monkeypatch):
    assert _run_cli_in_process(monkeypatch, smoke_workspace, ["history"]) == 0


def test_cli_step_smoke_invalid_control(smoke_workspace):
    # Keep one genuine `python -m toas` subprocess smoke for package entrypoint parity.
    result = run_cli(smoke_workspace, ["step", "--control", "/invalid-cmd"])
    assert result.returncode == 0
    assert "error" in result.stdout.lower() or "unknown command" in result.stdout.lower()


def test_cli_transcript_smoke(smoke_workspace, monkeypatch):
    """Verify 'toas transcript' projection works in a materialized workspace.

    Transcript projection is the single transcript-shaped surface; resume-from-
    lineage is this projection redirected into the working transcript file,
    not a separate writeback command.
    """
    assert _run_cli_in_process(monkeypatch, smoke_workspace, ["transcript"]) == 0
