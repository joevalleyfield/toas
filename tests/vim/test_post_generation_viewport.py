from __future__ import annotations

import os
from pathlib import Path

from vim_terminal import EOF, spawn


def test_vim_step_preserves_viewport_when_canonical_output_shrinks(tmp_path: Path) -> None:
    script = Path(__file__).with_name("post_generation_canonicalization_viewport.vim").resolve()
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
    errors = tmp_path / "viewport-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
