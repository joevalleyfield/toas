from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_VIM_DIR = _ROOT / "tests" / "vim"

_EDGE_CASE_MODULES = (
    ("resubscribe_dedup", "vim_plugin_local_host_resubscribe_dedup.py"),
    ("stream_policy_persist", "vim_plugin_local_host_stream_policy_persist.py"),
    ("cancel_terminality", "vim_plugin_local_host_cancel_terminality.py"),
    ("cancel_stale_fallback", "vim_plugin_local_host_cancel_stale_fallback.py"),
)


def _load_vim_module(module_name: str, filename: str):
    existing = sys.modules.get(module_name)
    if existing is None:
        spec = importlib.util.spec_from_file_location(module_name, _VIM_DIR / filename)
        assert spec is not None and spec.loader is not None
        existing = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = existing
        spec.loader.exec_module(existing)
    return existing


@pytest.fixture(scope="module")
def follow_edge_results() -> dict[str, dict]:
    runner = _load_vim_module("_toas_test_vim_unit_runner", "vim_unit_runner.py")
    modules = {
        key: _load_vim_module(f"_toas_test_vim_{key}", filename)
        for key, filename in _EDGE_CASE_MODULES
    }
    with tempfile.TemporaryDirectory(prefix="toas-vim-follow-edges-") as td:
        tdp = Path(td)
        cases = [mod.build_case(tdp) for mod in modules.values()]
        batch = runner.run_vim_unit_cases(
            cases,
            vim_bin="vim",
            timeout_s=45.0 if sys.platform == "win32" else 15.0,
            cwd=tdp,
        )

    assert batch.ok, {
        "returncode": batch.returncode,
        "results": batch.results,
        "stdout": batch.stdout[-1200:],
        "stderr": batch.stderr[-1200:],
    }
    results: dict[str, dict] = {}
    for key, mod in modules.items():
        result = batch.results[key]["result"]
        assert mod.validate(result), (key, result)
        results[key] = result
    return results


def test_local_host_resubscribe_dedups_replayed_event_sequences(
    follow_edge_results: dict[str, dict],
):
    result = follow_edge_results["resubscribe_dedup"]
    assert result["run_id"] == "rresubdedup1"
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "one-\ntwo" in result["text"]
    assert "one-\none-\ntwo" not in result["text"]


def test_local_host_resubscribe_preserves_stream_policy(
    follow_edge_results: dict[str, dict],
):
    result = follow_edge_results["stream_policy_persist"]
    assert result["run_id"] == "rpolicy1"
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "one-\ntwo" in result["text"]


def test_local_host_follow_watch_converges_to_cancelled_terminal_state(
    follow_edge_results: dict[str, dict],
):
    result = follow_edge_results["cancel_terminality"]
    assert result["run_id"] == "rcancel123"
    assert result["status"] == "cancelled"
    assert result["transport"] == "local_host_async"
    assert "waiting" in result["text"]


def test_local_host_cancel_rejects_stale_nonterminal_fallback_frames(
    follow_edge_results: dict[str, dict],
):
    result = follow_edge_results["cancel_stale_fallback"]
    assert result["ok"] is True
    assert "empty or partial local_host response" in result["exception"]
