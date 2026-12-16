from __future__ import annotations

import os
import subprocess
from pathlib import Path


def test_vim_step_ends_with_single_trailing_blank_line(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    script = root / "tests" / "vim" / "step_trailing_blank_line.vim"
    result = subprocess.run(
        [
            "vim",
            "-Nu",
            "NONE",
            "-i",
            "NONE",
            "-n",
            "-es",
            "-V1",
            "-S",
            script.as_posix(),
        ],
        cwd=tmp_path,
        env={**os.environ, "TOAS_TEST_REPO": root.as_posix()},
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    errors_file = tmp_path / "trailing-errors.txt"
    errors_text = errors_file.read_text(encoding="utf-8") if errors_file.exists() else ""
    assert result.returncode == 0, errors_text or (result.stderr + result.stdout)
    assert errors_text == ""
