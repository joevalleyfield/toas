from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

MINT_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / ".agents"
    / "skills"
    / "record-task"
    / "scripts"
    / "mint_task.py"
)


def test_mint_task_normalizes_keywords_lifecycle_relationships_and_sync(tmp_path: Path) -> None:
    (tmp_path / "tasks" / "open").mkdir(parents=True)
    sync_marker = tmp_path / "synced.txt"
    sync_script = tmp_path / "tasks" / "scripts" / "sync_workboard.py"
    sync_script.parent.mkdir(parents=True)
    sync_script.write_text(
        f"from pathlib import Path\nPath({str(sync_marker)!r}).write_text('ok', encoding='utf-8')\n",
        encoding="utf-8",
    )
    env = {**os.environ, "TOAS_WORKSPACE": str(tmp_path)}

    # 1. Mixed comma + space keywords with explicit inception lifecycle marker
    r1 = subprocess.run(
        [
            sys.executable,
            str(MINT_SCRIPT),
            "--title",
            "Mixed keyword inception test",
            "--intent",
            "Verify keyword normalization.",
            "--kind",
            "bugfix",
            "--keywords",
            "surface,implementation,inception",
            "Implementation",
            "tooling",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    created_1 = Path(r1.stdout.strip().removeprefix("Created task: "))
    text_1 = created_1.read_text(encoding="utf-8")
    assert "keywords: inception, bugfix, surface, implementation, tooling\n" in text_1
    assert "active" not in text_1.splitlines()[5]
    assert sync_marker.read_text(encoding="utf-8") == "ok"

    # 2. Default invocation marks active, supports --depends-on, warns on missing handle
    r2 = subprocess.run(
        [
            sys.executable,
            str(MINT_SCRIPT),
            "--title",
            "Default active follow-on",
            "--parent",
            created_1.stem,
            "--depends-on",
            "260101-nonexistent",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    created_2 = Path(r2.stdout.strip().removeprefix("Created task: "))
    text_2 = created_2.read_text(encoding="utf-8")
    assert "keywords: active, feature\n" in text_2
    assert f"Parent: `{created_1.stem}`\n" in text_2
    assert "Depends on: `260101-nonexistent`\n" in text_2
    assert "260101-nonexistent" in r2.stderr
    assert created_1.stem not in r2.stderr

    # 3. Conflicting lifecycle markers fail closed
    r3 = subprocess.run(
        [
            sys.executable,
            str(MINT_SCRIPT),
            "--title",
            "Conflict test",
            "--keywords",
            "active,inception",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert r3.returncode == 2
    assert "conflicting lifecycle keywords" in r3.stderr
