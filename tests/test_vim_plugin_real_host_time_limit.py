from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path


def _run_scenario(scenario: str) -> dict[str, object]:
    root = Path(__file__).resolve().parents[1]
    script = root / "tests" / "vim" / "vim_plugin_real_host_time_limit.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(script),
            "--vim-bin",
            "vim",
            "--timeout-s",
            "25",
            "--scenario",
            scenario,
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout
    payload = json.loads(proc.stdout.strip())
    assert payload["ok"] is True
    return payload["result"]


def test_real_host_time_limit_double():
    # 1) <leader>t doubled remaining time and allowed the 1.2s command to finish past its 1s timeout.
    r_double = _run_scenario("double")
    assert r_double["tl"]["outcome"] == "doubled"
    assert "time limit doubled (" in r_double["notice"]
    assert "remaining)" in r_double["notice"]
    assert r_double["status"] == "succeeded"
    assert "vim-doubled-ok" in r_double["text"]
    assert "exit=0" in r_double["text"]


def test_real_host_time_limit_remove_and_cancel():
    # 2) <leader>T removed the time limit, survived past 1s, and <leader>x cancelled it cleanly.
    r_remove = _run_scenario("remove_and_cancel")
    assert r_remove["tl"]["outcome"] == "removed"
    assert "no time limit" in r_remove["notice"]
    assert r_remove["status"] == "cancelled"


def test_real_host_time_limit_already_timed_out():
    # 3) <leader>t after timeout reports already timed out and leaves terminal result intact.
    r_to = _run_scenario("already_timed_out")
    assert r_to["tl"]["outcome"] == "already_timed_out"
    assert "already timed out" in r_to["notice"]
    assert "timed out after 1s" in r_to["before"]
    assert r_to["after"] == r_to["before"]


def test_real_host_time_limit_unlimited():
    # 4) Unlimited user $ shell reports no time limit while running and already succeeded after exit.
    r_unlim = _run_scenario("unlimited")
    assert r_unlim["mid_tl"]["outcome"] == "no_time_limit"
    assert "run has no time limit" in r_unlim["mid_notice"]
    assert r_unlim["status"] == "succeeded"
    assert r_unlim["after_tl"]["outcome"] == "already_finished"
    assert "already succeeded" in r_unlim["after_notice"]
