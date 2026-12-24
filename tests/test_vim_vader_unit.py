from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Bounded Vader -Es runner targets POSIX Vim; Windows Vim contracts run via vim_terminal.py",
)

_ROOT = Path(__file__).resolve().parents[1]
_VADER_SPECS = sorted((_ROOT / "tests" / "vim").glob("*.vader"))


def _load_run_vader_spec():
    module_name = "_toas_test_run_vader"
    existing = sys.modules.get(module_name)
    if existing is None:
        spec = importlib.util.spec_from_file_location(
            module_name, _ROOT / "tests" / "vim" / "run_vader.py"
        )
        assert spec is not None and spec.loader is not None
        existing = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = existing
        spec.loader.exec_module(existing)
    return existing.run_vader_spec


def _vader_dir(root: Path) -> Path:
    override = os.environ.get("TOAS_VADER_DIR", "")
    if override:
        return Path(override).expanduser().resolve()
    return root / "tests" / "vendor" / "vader.vim"


@pytest.mark.timeout(30)
@pytest.mark.parametrize("spec", _VADER_SPECS, ids=[p.stem for p in _VADER_SPECS])
def test_vim_vader_unit_spec(spec: Path) -> None:
    vader_dir = _vader_dir(_ROOT)
    if not (vader_dir / "plugin" / "vader.vim").is_file():
        pytest.skip(
            f"vader.vim not installed at {vader_dir}; run scripts/fetch_vader.sh or set TOAS_VADER_DIR"
        )

    run_vader_spec = _load_run_vader_spec()
    res = run_vader_spec(
        spec,
        root=_ROOT,
        vader_dir=vader_dir,
        vim_bin=os.environ.get("TOAS_TEST_VIM_BIN", "vim"),
        timeout_s=5.0,
    )
    assert res.status == "PASS", (
        f"{res.status} ({res.elapsed_s:.2f}s, rc={res.returncode}):\n{res.output}"
    )
