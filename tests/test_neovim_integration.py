from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from toas.runtime.native_tool_ingress import project_native_tool_calls

pytestmark = pytest.mark.slow

_ROOT = Path(__file__).resolve().parents[1]


def _require_nvim() -> str:
    nvim = shutil.which("nvim")
    if nvim is None:
        pytest.skip("nvim not available")
    return nvim


def test_neovim_real_host_plugin_surface_smoke() -> None:
    nvim = _require_nvim()
    script = _ROOT / "tests" / "vim" / "vim_plugin_real_host_smoke.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--vim-bin", nvim, "--timeout-s", "20"],
        cwd=str(_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=40,
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout
    payload = json.loads(proc.stdout.strip())
    assert payload["ok"] is True
    result = payload["result"]
    assert result["run_id"] != ""
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "hello from fake llm" in result["text"]


def test_neovim_outline_vsplit_async_refresh(tmp_path: Path) -> None:
    nvim = _require_nvim()
    script = _ROOT / "tests" / "vim" / "outline_vsplit.vim"
    proc = subprocess.run(
        [nvim, "--headless", "-u", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()],
        cwd=str(tmp_path),
        env={
            **os.environ,
            "TOAS_TEST_REPO": _ROOT.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    errors = tmp_path / "outline-errors.txt"
    assert errors.exists(), proc.stderr + "\n" + proc.stdout
    assert proc.returncode == 0, errors.read_text(encoding="utf-8") + "\n" + proc.stderr


def test_neovim_flip_view(tmp_path: Path) -> None:
    nvim = _require_nvim()
    script = _ROOT / "tests" / "vim" / "flip_view.vim"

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

    proc = subprocess.run(
        [nvim, "--headless", "-u", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()],
        cwd=str(tmp_path),
        env={
            **os.environ,
            "TOAS_TEST_REPO": _ROOT.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
            "PYTHONPATH": os.pathsep.join(
                [str(_ROOT / "src"), os.environ.get("PYTHONPATH", "")]
            ),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    errors = tmp_path / "flip-view-errors.txt"
    assert errors.exists(), proc.stderr + "\n" + proc.stdout
    assert proc.returncode == 0, errors.read_text(encoding="utf-8") + "\n" + proc.stderr


def test_neovim_reload_and_syntax(tmp_path: Path) -> None:
    nvim = _require_nvim()
    vim_copy = tmp_path / "vim"
    (vim_copy / "autoload" / "toas").mkdir(parents=True)
    (vim_copy / "plugin").mkdir(parents=True)
    (vim_copy / "syntax").mkdir(parents=True)
    plugin_copy = vim_copy / "plugin" / "toas.vim"
    syntax_copy = vim_copy / "syntax" / "toas_transcript.vim"
    shutil.copy2(
        _ROOT / "vim" / "autoload" / "toas" / "transport.vim",
        vim_copy / "autoload" / "toas" / "transport.vim",
    )
    shutil.copy2(_ROOT / "vim" / "plugin" / "toas.vim", plugin_copy)
    shutil.copy2(_ROOT / "vim" / "syntax" / "toas_transcript.vim", syntax_copy)

    env = {
        **os.environ,
        "TOAS_TEST_PLUGIN": plugin_copy.as_posix(),
        "TOAS_TEST_SYNTAX": syntax_copy.as_posix(),
    }
    proc = subprocess.run(
        [
            nvim,
            "--headless",
            "-u",
            "NONE",
            "-i",
            "NONE",
            "-n",
            "-S",
            "tests/vim/reload_and_syntax.vim",
        ],
        cwd=str(_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout


def test_neovim_host_lifecycle_pid_and_reset(tmp_path: Path) -> None:
    nvim = _require_nvim()
    session = tmp_path / "session.md"
    session.write_text("## TOAS:USER\n\nhi\n", encoding="utf-8")
    out_file = tmp_path / "lifecycle.json"
    plugin = (_ROOT / "vim" / "plugin" / "toas.vim").as_posix().replace("'", "''")
    py_exe = Path(sys.executable).as_posix().replace("'", "''")
    workdir = tmp_path.as_posix().replace("'", "''")
    sess_q = session.as_posix().replace("'", "''")
    out_q = out_file.as_posix().replace("'", "''")

    script = tmp_path / "lifecycle.vim"
    script.write_text(
        "\n".join(
            [
                f"execute 'source ' . fnameescape('{plugin}')",
                f"let g:toas_workdir = '{workdir}'",
                f"let g:ToasTestLocalHostStartCmd = ['{py_exe}', '-m', 'toas', 'host', 'serve', '--session', '{sess_q}', '--stdio-json']",
                "let g:toas_transport_mode = 'local_host'",
                "call ToasHostStart()",
                "let g:pid_started = str2nr(trim(execute('ToasHostPid')))",
                "let g:dbg_started = trim(execute('ToasHostDebug'))",
                "ToasResetState",
                "let g:pid_reset = str2nr(trim(execute('ToasHostPid')))",
                "let g:dbg_reset = trim(execute('ToasHostDebug'))",
                f"call writefile([json_encode({{'is_nvim': toas#transport#is_nvim(), 'pid_started': g:pid_started, 'dbg_started': g:dbg_started, 'pid_reset': g:pid_reset, 'dbg_reset': g:dbg_reset}})], '{out_q}')",
                "qa!",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    proc = subprocess.run(
        [nvim, "--headless", "-u", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()],
        cwd=str(tmp_path),
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(
                [str(_ROOT / "src"), os.environ.get("PYTHONPATH", "")]
            ),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, proc.stderr + "\n" + proc.stdout
    data = json.loads(out_file.read_text(encoding="utf-8").strip())
    assert data["is_nvim"] == 1
    assert data["pid_started"] > 0
    assert "'host_job_status': 'run'" in data["dbg_started"]
    assert "'host_channel_status': 'open'" in data["dbg_started"]
    assert data["pid_reset"] == -1
    assert "'host_job_status': 'none'" in data["dbg_reset"]
