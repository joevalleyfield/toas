from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_VADER_SPECS = sorted((_ROOT / "tests" / "vim").glob("*.vader"))
_HEAVY_SPECS = frozenset(
    {"streaming_watch_delivery_health.vader", "transcript_syntax_probe.vader"}
)


def _partition_vader_specs(specs: list[Path]) -> list[tuple[str, list[Path]]]:
    heavy = [p for p in specs if p.name in _HEAVY_SPECS]
    fast = [p for p in specs if p.name not in _HEAVY_SPECS]
    chunks: list[tuple[str, list[Path]]] = []
    if heavy:
        chunks.append(("heavy", heavy))
    if fast:
        chunks.append(("unit", fast))
    return chunks


_VADER_CHUNKS = _partition_vader_specs(_VADER_SPECS)


def _load_run_vader_specs():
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
    return existing.run_vader_specs


def _vader_dir(root: Path) -> Path:
    override = os.environ.get("TOAS_VADER_DIR", "")
    if override:
        return Path(override).expanduser().resolve()
    return root / "tests" / "vendor" / "vader.vim"


@pytest.mark.timeout(45)
@pytest.mark.parametrize(
    ("chunk_id", "specs"),
    _VADER_CHUNKS,
    ids=[chunk_id for chunk_id, _ in _VADER_CHUNKS],
)
def test_vim_vader_unit_spec(chunk_id: str, specs: list[Path]) -> None:
    del chunk_id
    vader_dir = _vader_dir(_ROOT)
    if not (vader_dir / "plugin" / "vader.vim").is_file():
        pytest.skip(
            f"vader.vim not installed at {vader_dir}; run scripts/fetch_vader.sh or set TOAS_VADER_DIR"
        )

    run_vader_specs = _load_run_vader_specs()
    res = run_vader_specs(
        specs,
        root=_ROOT,
        vader_dir=vader_dir,
        vim_bin=os.environ.get("TOAS_TEST_VIM_BIN", "vim"),
        timeout_s=max(15.0, 2.0 * len(specs)),
    )
    assert res.status == "PASS", (
        f"{res.status} ({res.elapsed_s:.2f}s, rc={res.returncode}):\n{res.output}"
    )
