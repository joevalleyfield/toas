from __future__ import annotations

import sys
from pathlib import Path

_VIM_DIR = str(Path(__file__).resolve().parent / "vim")
if _VIM_DIR not in sys.path:
    sys.path.insert(0, _VIM_DIR)

import vim_plugin_local_host_prompt_progress as _progress_driver  # noqa: E402


def test_local_host_prompt_progress_renders_in_plugin_surface():
    payload = _progress_driver.run("vim", 45.0 if sys.platform == "win32" else 20.0)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert isinstance(result, dict)
    assert result["run_id"] != ""
    assert result["status"] == "succeeded"
    assert result["run_kind"] == "llm"
    assert result["transport"] == "local_host_async"
    assert "progress: prompt 1/3 (33%) | cache=0 | t=5ms" in result["text"]
    assert "final answer" in result["text"]
