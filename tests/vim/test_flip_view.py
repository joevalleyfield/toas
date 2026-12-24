from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from vim_terminal import EOF, spawn

from toas.runtime.native_tool_ingress import project_native_tool_calls


def test_vim_toas_flip_view_cycle_diff_original_and_undo(tmp_path: Path) -> None:
    script = Path(__file__).with_name("flip_view.vim").resolve()
    repo = script.parents[2]

    original = project_native_tool_calls(
        "Updating app.py.",
        [
            {
                "id": "call_1",
                "type": "function",
                "function": {
                    "name": "replace_block",
                    "arguments": json.dumps(
                        {
                            "path": "app.py",
                            "search_block": "def greet():\n    return 'old'\n",
                            "replacement_block": "def greet():\n    return 'new'\n",
                            "match_mode": "strict",
                        }
                    ),
                },
            }
        ],
        view="json",
    )
    toas_dir = tmp_path / ".toas"
    toas_dir.mkdir()
    (toas_dir / "events.jsonl").write_text(
        "\n".join(
            json.dumps(ev)
            for ev in [
                {"id": "m_u1", "parent": None, "role": "user", "content": "Update app.py"},
                {"id": "m_a1", "parent": "m_u1", "role": "assistant", "content": original},
                {
                    "kind": "llm_call",
                    "payload": {"message_id": "m_a1", "response": {"content": "Updating app.py."}},
                },
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (toas_dir / "session.md").write_text(
        f"## TOAS:USER\n\nUpdate app.py\n\n## TOAS:ASSISTANT\n\n{original}\n",
        encoding="utf-8",
    )

    args = ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()]
    child = spawn(
        "vim",
        args,
        cwd=str(tmp_path),
        env={
            **os.environ,
            "TOAS_TEST_REPO": repo.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
        },
    )
    try:
        child.expect(EOF)
    finally:
        child.close()
    errors = tmp_path / "flip-view-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
