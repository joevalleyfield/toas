"""Batched pure/mocked VimScript unit tests running in a single `vim -es -S` boot."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_VIM_DIR = _ROOT / "tests" / "vim"


def _load_runner():
    module_name = "_toas_test_vim_unit_runner"
    existing = sys.modules.get(module_name)
    if existing is None:
        spec = importlib.util.spec_from_file_location(
            module_name, _VIM_DIR / "vim_unit_runner.py"
        )
        assert spec is not None and spec.loader is not None
        existing = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = existing
        spec.loader.exec_module(existing)
    return existing


def _strip_vim_exit_trailer(script_path: Path) -> str:
    """Return a standalone Vim test script body without its trailing cquit/qa! block."""
    lines = script_path.read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines):
        if line.startswith("if !empty(v:errors)") or line.startswith("call writefile(v:errors"):
            return "\n".join(lines[:idx]).rstrip()
    return "\n".join(lines).rstrip()


def _finalize_success_case(name: str, streamed_text: str, lane: str) -> str:
    encoded = json.dumps(streamed_text)[1:-1]
    return "\n".join(
        [
            "let g:toas_sid = ''",
            'for g:script_line in split(execute(\'scriptnames\'), "\\n")',
            "  if g:script_line =~# 'toas\\.vim$'",
            "    let g:toas_sid = '<SNR>' . matchstr(g:script_line, '^\\s*\\zs\\d\\+\\ze:') . '_'",
            "  endif",
            "endfor",
            "let g:FinalizeFn = function(g:toas_sid . 'toas_finalize_success_text')",
            f'let g:final_text = call(g:FinalizeFn, ["{encoded}", \'{lane}\'])',
            "let g:result = {'text': g:final_text}",
        ]
    )


def _prepare_reload_copy(tmp_dir: Path) -> tuple[Path, Path]:
    vim_copy = tmp_dir / "reload_vim" / "vim"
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
    return plugin_copy, syntax_copy


@pytest.fixture(scope="module")
def vim_unit_batch_results() -> dict[str, dict]:
    runner = _load_runner()
    VimUnitCase = runner.VimUnitCase
    vim_quote = runner.vim_quote

    hallucinated_stream = (
        "I will inspect the cwd.\n"
        "```yaml\n"
        "operation: shell\n"
        "arguments:\n"
        '  argv: ["pwd"]\n'
        "```\n\n"
        "## RESULT\n\n"
        "/workspace\n\n"
        "## TOAS:USER\n\n"
        "Can you also list files?\n\n"
        "## TOAS:ASSISTANT\n\n"
        "Sure, here is ls.\n"
    )
    command_dedup_stream = (
        "running: pwd\r\n"
        "/workspace\r\n"
        "\r\n## TOAS:USER\r\n\r\n"
        "$ pwd\r\n\r\n"
        "## RESULT\r\n\r\n"
        "[OK] shell: exit=0\r\n"
        "```text\r\n"
        "/workspace\r\n"
        "```\r\n"
    )

    with tempfile.TemporaryDirectory(prefix="toas-vim-unit-cases-") as td:
        tdp = Path(td)
        trailing_dir = tdp / "trailing"
        trailing_dir.mkdir()
        plugin_copy, syntax_copy = _prepare_reload_copy(tdp)

        channel_folds_body = _strip_vim_exit_trailer(_VIM_DIR / "channel_folds.vim")
        trailing_body = "\n".join(
            [
                f"let $TOAS_TEST_REPO = '{vim_quote(_ROOT)}'",
                _strip_vim_exit_trailer(_VIM_DIR / "step_trailing_blank_line.vim"),
            ]
        )
        reload_body = "\n".join(
            [
                f"let $TOAS_TEST_PLUGIN = '{vim_quote(plugin_copy)}'",
                f"let $TOAS_TEST_SYNTAX = '{vim_quote(syntax_copy)}'",
                f"let $TOAS_TEST_PYTHON = '{vim_quote(Path(sys.executable))}'",
                _strip_vim_exit_trailer(_VIM_DIR / "reload_and_syntax.vim"),
            ]
        )

        cases = [
            VimUnitCase(
                name="hallucinated_follow_on",
                body=_finalize_success_case(
                    "hallucinated_follow_on", hallucinated_stream, "llm_answer"
                ),
                source_plugin=True,
                cwd=tdp,
            ),
            VimUnitCase(
                name="command_transcript_dedup",
                body=_finalize_success_case(
                    "command_transcript_dedup", command_dedup_stream, "tool"
                ),
                source_plugin=True,
                cwd=tdp,
            ),
            VimUnitCase(
                name="channel_folds",
                body=channel_folds_body,
                source_plugin=False,
                cwd=_ROOT,
            ),
            VimUnitCase(
                name="step_trailing_blank_line",
                body=trailing_body,
                source_plugin=False,
                cwd=trailing_dir,
            ),
            VimUnitCase(
                name="reload_and_syntax",
                body=reload_body,
                source_plugin=False,
                cwd=_ROOT,
            ),
        ]

        batch = runner.run_vim_unit_cases(cases, vim_bin="vim", timeout_s=20.0, cwd=_ROOT)

    assert batch.ok, {
        "returncode": batch.returncode,
        "results": batch.results,
        "stdout": batch.stdout[-1200:],
        "stderr": batch.stderr[-1200:],
    }
    return batch.results


def test_local_host_hallucinated_follow_on_does_not_clip_assistant_tool_prelude(
    vim_unit_batch_results: dict[str, dict],
) -> None:
    result = vim_unit_batch_results["hallucinated_follow_on"]["result"]
    assert "I will inspect the cwd." in result["text"]
    assert "operation: shell" in result["text"]
    assert 'argv: ["pwd"]' in result["text"]
    assert "## RESULT" in result["text"]
    assert "/workspace" in result["text"]
    assert "Can you also list files?" not in result["text"]
    assert "Sure, here is ls." not in result["text"]


def test_local_host_command_transcript_dedup_prefers_canonical_tool_projection(
    vim_unit_batch_results: dict[str, dict],
) -> None:
    result = vim_unit_batch_results["command_transcript_dedup"]["result"]
    assert result["text"].startswith("## TOAS:USER")
    assert "## RESULT" in result["text"]
    assert "[OK] shell: exit=0" in result["text"]
    assert "```text" in result["text"]
    assert "/workspace" in result["text"]
    assert "running: pwd" not in result["text"]


def test_transcript_channel_highlighting_and_folds(
    vim_unit_batch_results: dict[str, dict],
) -> None:
    entry = vim_unit_batch_results["channel_folds"]
    assert entry["ok"] is True
    assert entry["errors"] == []


def test_vim_step_ends_with_single_trailing_blank_line(
    vim_unit_batch_results: dict[str, dict],
) -> None:
    entry = vim_unit_batch_results["step_trailing_blank_line"]
    assert entry["ok"] is True
    assert entry["errors"] == []


def test_vim_toas_reload_and_syntax(
    vim_unit_batch_results: dict[str, dict],
) -> None:
    entry = vim_unit_batch_results["reload_and_syntax"]
    assert entry["ok"] is True
    assert entry["errors"] == []
