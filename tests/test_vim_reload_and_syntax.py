from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def test_vim_toas_reload_and_syntax(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    vim_copy = tmp_path / "vim"
    (vim_copy / "autoload" / "toas").mkdir(parents=True)
    (vim_copy / "plugin").mkdir(parents=True)
    (vim_copy / "syntax").mkdir(parents=True)
    plugin_copy = vim_copy / "plugin" / "toas.vim"
    syntax_copy = vim_copy / "syntax" / "toas_transcript.vim"
    shutil.copy2(
        root / "vim" / "autoload" / "toas" / "transport.vim",
        vim_copy / "autoload" / "toas" / "transport.vim",
    )
    shutil.copy2(root / "vim" / "plugin" / "toas.vim", plugin_copy)
    shutil.copy2(root / "vim" / "syntax" / "toas_transcript.vim", syntax_copy)

    env = {
        **os.environ,
        "TOAS_TEST_PLUGIN": plugin_copy.as_posix(),
        "TOAS_TEST_SYNTAX": syntax_copy.as_posix(),
        "TOAS_TEST_PYTHON": sys.executable,
    }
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
            "tests/vim/reload_and_syntax.vim",
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr + result.stdout
