from __future__ import annotations

from _vim_driver import load_vim_driver


def _run(script_name: str) -> dict:
    payload = load_vim_driver(script_name).run("vim", 12.0)
    assert payload["ok"] is True, payload
    return payload["result"]


def test_local_host_resubscribe_dedups_replayed_event_sequences():
    result = _run("vim_plugin_local_host_resubscribe_dedup.py")
    assert result["run_id"] == "rresubdedup1"
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "one-\ntwo" in result["text"]
    assert "one-\none-\ntwo" not in result["text"]


def test_local_host_resubscribe_preserves_stream_policy():
    result = _run("vim_plugin_local_host_stream_policy_persist.py")
    assert result["run_id"] == "rpolicy1"
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "one-\ntwo" in result["text"]


def test_local_host_follow_watch_converges_to_cancelled_terminal_state():
    result = _run("vim_plugin_local_host_cancel_terminality.py")
    assert result["run_id"] == "rcancel123"
    assert result["status"] == "cancelled"
    assert result["transport"] == "local_host_async"
    assert "waiting" in result["text"]


def test_local_host_cancel_rejects_stale_nonterminal_fallback_frames():
    result = _run("vim_plugin_local_host_cancel_stale_fallback.py")
    assert result["ok"] is True
    assert "empty or partial local_host response" in result["exception"]
