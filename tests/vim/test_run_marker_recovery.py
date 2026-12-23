from __future__ import annotations

import os
from pathlib import Path

from vim_terminal import EOF, spawn


def test_vim_run_marker_guard_repair_and_recover(tmp_path: Path) -> None:
    script = Path(__file__).with_name("run_marker_recovery.vim").resolve()
    repo = script.parents[2]
    args = ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()]
    child = spawn(
        "vim",
        args,
        cwd=str(tmp_path),
        env={**os.environ, "TOAS_TEST_REPO": repo.as_posix()},
    )
    try:
        child.expect(EOF)
    finally:
        child.close()
    errors = tmp_path / "run-marker-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
