from __future__ import annotations

import os
import sys
from pathlib import Path

from fast_toas_cmd import fast_toas_env
from vim_terminal import EOF, spawn


def test_vim_toas_outline_vsplit_jump_depth_and_toggle(tmp_path: Path) -> None:
    script = Path(__file__).with_name("outline_vsplit.vim").resolve()
    repo = script.parents[2]
    args = ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()]
    child = spawn(
        "vim",
        args,
        cwd=str(tmp_path),
        timeout=45 if sys.platform == "win32" else 30,
        env=fast_toas_env(
            {
                **os.environ,
                "TOAS_TEST_REPO": repo.as_posix(),
                "TOAS_TEST_PYTHON": sys.executable,
            }
        ),
    )
    try:
        child.expect(EOF)
    finally:
        child.close()
    errors = tmp_path / "outline-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
