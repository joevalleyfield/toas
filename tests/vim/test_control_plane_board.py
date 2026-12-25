from __future__ import annotations

import os
import sys
from pathlib import Path

from vim_terminal import EOF, spawn


def test_vim_toas_board_vsplit_render_dismiss_jump_and_toggle(tmp_path: Path) -> None:
    script = Path(__file__).with_name("board_vsplit.vim").resolve()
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
    errors = tmp_path / "board-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
