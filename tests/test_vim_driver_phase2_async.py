from __future__ import annotations

import sys
from pathlib import Path

_VIM_DIR = str(Path(__file__).resolve().parent / "vim")
if _VIM_DIR not in sys.path:
    sys.path.insert(0, _VIM_DIR)

import vim_driver_phase2_async as _phase2  # noqa: E402


def test_vim_driver_phase2_async_smoke():
    delay_ms = 120 if sys.platform == "win32" else 15
    payload = _phase2.run_phase2(vim_bin="vim", timeout_s=5.0, delay_ms=delay_ms)
    assert payload["ok"] is True, payload
    assert "START" in str(payload["output_text"])
    assert "ASYNC_DONE" in str(payload["output_text"])
    # polls removed — was based on isalive() polling which doesn't reap the child;
    # replaced with child.expect(pexpect.EOF) which correctly detects process exit.
    assert int(payload["elapsed_ms"]) < 5000  # type: ignore[arg-type]
