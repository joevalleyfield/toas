from __future__ import annotations

import os
import sys
from pathlib import Path

from vim_terminal import EOF, spawn


def test_vim_abridge_recovery_and_divergence_refusal(tmp_path: Path) -> None:
    script = Path(__file__).with_name("abridge_recovery.vim").resolve()
    repo = script.parents[2]
    args = ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()]
    child = spawn(
        "vim",
        args,
        cwd=str(tmp_path),
        env={
            **os.environ,
            "TOAS_TEST_REPO": repo.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
        },
    )
    try:
        child.expect(EOF)
    finally:
        child.close()
    errors = tmp_path / "abridge-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
