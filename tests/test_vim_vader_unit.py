from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Bounded Vader -Es runner targets POSIX Vim; Windows Vim contracts run via vim_terminal.py",
)


def _vader_dir(root: Path) -> Path:
    import os

    override = os.environ.get("TOAS_VADER_DIR", "")
    if override:
        return Path(override).expanduser().resolve()
    return root / "tests" / "vendor" / "vader.vim"


@pytest.mark.timeout(120)
def test_vim_vader_unit_suite() -> None:
    root = Path(__file__).resolve().parents[1]
    vader_dir = _vader_dir(root)
    if not (vader_dir / "plugin" / "vader.vim").is_file():
        pytest.skip(
            f"vader.vim not installed at {vader_dir}; run scripts/fetch_vader.sh or set TOAS_VADER_DIR"
        )

    runner = root / "tests" / "vim" / "run_vader.py"
    proc = subprocess.run(
        [sys.executable, str(runner), "--timeout-s", "5"],
        cwd=str(root),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
