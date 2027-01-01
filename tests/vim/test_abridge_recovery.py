from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fast_toas_cmd import fast_toas_env


def test_vim_abridge_recovery_and_divergence_refusal(tmp_path: Path) -> None:
    script = Path(__file__).with_name("abridge_recovery.vim").resolve()
    repo = script.parents[2]
    vim_bin = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    proc = subprocess.run(
        [vim_bin, "-Nu", "NONE", "-i", "NONE", "-n", "-es", "-S", script.as_posix()],
        cwd=str(tmp_path),
        env=fast_toas_env(
            {
                **os.environ,
                "TOAS_TEST_REPO": repo.as_posix(),
                "TOAS_TEST_PYTHON": sys.executable,
            }
        ),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=45 if sys.platform == "win32" else 20,
    )
    errors = tmp_path / "abridge-errors.txt"
    assert errors.exists(), proc.stderr + "\n" + proc.stdout
    assert proc.returncode == 0, errors.read_text(encoding="utf-8") + "\n" + proc.stderr
