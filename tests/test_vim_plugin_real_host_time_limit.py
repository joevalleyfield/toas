from __future__ import annotations

import sys
from pathlib import Path

import pytest

_VIM_DIR = str(Path(__file__).resolve().parent / "vim")
if _VIM_DIR not in sys.path:
    sys.path.insert(0, _VIM_DIR)

import vim_plugin_real_host_time_limit as _tl_driver  # noqa: E402


@pytest.fixture(scope="module")
def _time_limit_results() -> dict[str, dict[str, object]]:
    payload = _tl_driver.run(vim_bin="vim", timeout_s=50.0 if sys.platform == "win32" else 25.0)
    assert payload.get("ok") is True, payload
    return {
        name: payload[name]["result"]
        for name in ("double", "remove_and_cancel", "already_timed_out", "unlimited")
    }


def test_real_host_time_limit_double(_time_limit_results):
    # 1) <leader>t doubled remaining time and allowed the 1.2s command to finish past its 1s timeout.
    r_double = _time_limit_results["double"]
    assert r_double["tl"]["outcome"] == "doubled"
    assert "time limit doubled (" in r_double["notice"]
    assert "remaining)" in r_double["notice"]
    assert r_double["status"] == "succeeded"
    assert "vim-doubled-ok" in r_double["text"]
    assert "exit=0" in r_double["text"]


def test_real_host_time_limit_remove_and_cancel(_time_limit_results):
    # 2) <leader>T removed the time limit, survived past 1s, and <leader>x cancelled it cleanly.
    r_remove = _time_limit_results["remove_and_cancel"]
    assert r_remove["tl"]["outcome"] == "removed"
    assert "no time limit" in r_remove["notice"]
    assert r_remove["status"] == "cancelled"


def test_real_host_time_limit_already_timed_out(_time_limit_results):
    # 3) <leader>t after timeout reports already timed out and leaves terminal result intact.
    r_to = _time_limit_results["already_timed_out"]
    assert r_to["tl"]["outcome"] == "already_timed_out"
    assert "already timed out" in r_to["notice"]
    assert "timed out after 1s" in r_to["before"]
    assert r_to["after"] == r_to["before"]


def test_real_host_time_limit_unlimited(_time_limit_results):
    # 4) Unlimited user $ shell reports no time limit while running and already succeeded after exit.
    r_unlim = _time_limit_results["unlimited"]
    assert r_unlim["mid_tl"]["outcome"] == "no_time_limit"
    assert "run has no time limit" in r_unlim["mid_notice"]
    assert r_unlim["status"] == "succeeded"
    assert r_unlim["after_tl"]["outcome"] == "already_finished"
    assert "already succeeded" in r_unlim["after_notice"]
