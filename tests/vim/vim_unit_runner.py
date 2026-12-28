"""Portable cross-platform VimScript unit runner using `vim -es -S`.

Runs one or more isolated VimScript test cases inside a single headless Vim
process (no PTY, no ConPTY, no `/dev/stderr`, no `vader.vim` dependency),
resetting buffers, timers, test globals, and `vim/plugin/toas.vim` state
between cases and collecting structured JSON results via `writefile()`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class VimUnitCase:
    name: str
    body: str | Sequence[str]
    source_plugin: bool = True
    cwd: Path | None = None


@dataclass(frozen=True)
class VimUnitBatchResult:
    ok: bool
    results: dict[str, dict[str, Any]]
    returncode: int
    elapsed_s: float
    stdout: str
    stderr: str


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def vim_quote(value: str | Path) -> str:
    text = value.as_posix() if isinstance(value, Path) else value
    return text.replace("'", "''")


def resolve_vim_bin(vim_bin: str | None = None) -> str:
    resolved = vim_bin or os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    if resolved == "vim":
        resolved = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    if os.name == "nt":
        resolved = shutil.which(resolved) or resolved
    return resolved


def _safe_filename(index: int, name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "case"
    return f"case_{index:03d}_{slug}.vim"


def _build_vim_argv(vim_bin: str, script_path: Path) -> list[str]:
    argv = [
        vim_bin,
        "-Nu",
        "NONE",
        "-n",
        "-i",
        "NONE",
        "-es",
        "-S",
        script_path.as_posix(),
    ]
    if os.name == "nt" and vim_bin.lower().endswith((".bat", ".cmd")):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", *argv]
    return argv


def run_vim_unit_cases(
    cases: Sequence[VimUnitCase],
    *,
    plugin_path: Path | None = None,
    vim_bin: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    cwd: Path | None = None,
) -> VimUnitBatchResult:
    """Execute one or more VimUnitCase entries in a single `vim -es -S` process."""
    if not cases:
        raise ValueError("cases must be non-empty")

    resolved_plugin = (plugin_path or (repo_root() / "vim" / "plugin" / "toas.vim")).resolve()
    resolved_vim = resolve_vim_bin(vim_bin)

    with tempfile.TemporaryDirectory(prefix="toas-vim-unit-") as td:
        tdp = Path(td)
        out_path = tdp / "results.json"
        manifest_path = tdp / "manifest.json"
        runner_script = tdp / "runner.vim"

        manifest: list[dict[str, Any]] = []
        for idx, case in enumerate(cases):
            body_text = case.body if isinstance(case.body, str) else "\n".join(case.body)
            case_script = tdp / _safe_filename(idx, case.name)
            case_script.write_text(body_text.rstrip() + "\n", encoding="utf-8", newline="\n")
            manifest.append(
                {
                    "name": case.name,
                    "script": case_script.as_posix(),
                    "source_plugin": 1 if case.source_plugin else 0,
                    "cwd": case.cwd.as_posix() if case.cwd is not None else "",
                }
            )

        manifest_path.write_text(json.dumps(manifest), encoding="utf-8", newline="\n")

        runner_lines = [
            "set nocompatible",
            "set hidden",
            "set noswapfile",
            "set shortmess+=I",
            "",
            "let s:initial_rtp = &rtp",
            "",
            "function! g:ToasUnitReset(plugin_path, source_plugin, case_cwd) abort",
            "  silent! call timer_stopall()",
            "  silent! tabonly!",
            "  silent! only!",
            "  for l:buf in range(1, bufnr('$'))",
            "    if bufexists(l:buf)",
            "      silent! execute 'bwipeout! ' . l:buf",
            "    endif",
            "  endfor",
            "  enew!",
            "  silent! syntax off",
            "  let &rtp = s:initial_rtp",
            "  set nocompatible hidden noswapfile shortmess+=I foldmethod=manual",
            "  setlocal foldmethod=manual",
            "  let v:errors = []",
            "  let v:errmsg = ''",
            "  for l:key in keys(g:)",
            "    if l:key =~# '^toas_' || l:key =~# '^ToasTest' || l:key ==# 'loaded_toas_plugin' || l:key ==# 'result'",
            "      silent! execute 'unlet! g:' . l:key",
            "    endif",
            "  endfor",
            "  if a:case_cwd !=# ''",
            "    execute 'lcd ' . fnameescape(a:case_cwd)",
            "  endif",
            "  if a:source_plugin",
            "    execute 'source ' . fnameescape(a:plugin_path)",
            "  endif",
            "endfunction",
            "",
            f"let s:plugin_path = '{vim_quote(resolved_plugin)}'",
            f"let s:manifest_path = '{vim_quote(manifest_path)}'",
            f"let s:out_path = '{vim_quote(out_path)}'",
            'let s:cases = json_decode(join(readfile(s:manifest_path), "\\n"))',
            "let g:__toas_unit_results = {}",
            "for s:case in s:cases",
            "  call g:ToasUnitReset(s:plugin_path, s:case.source_plugin, s:case.cwd)",
            "  let g:result = v:null",
            "  try",
            "    execute 'source ' . fnameescape(s:case.script)",
            "    let g:__toas_unit_results[s:case.name] = {",
            "          \\ 'ok': empty(v:errors) ? v:true : v:false,",
            "          \\ 'result': g:result,",
            "          \\ 'errors': copy(v:errors),",
            "          \\ }",
            "  catch",
            "    let g:__toas_unit_results[s:case.name] = {",
            "          \\ 'ok': v:false,",
            "          \\ 'result': g:result,",
            "          \\ 'errors': copy(v:errors),",
            "          \\ 'exception': v:exception,",
            "          \\ 'throwpoint': v:throwpoint,",
            "          \\ }",
            "  endtry",
            "endfor",
            "silent! call timer_stopall()",
            "call writefile([json_encode(g:__toas_unit_results)], s:out_path)",
            "qa!",
        ]
        runner_script.write_text("\n".join(runner_lines) + "\n", encoding="utf-8", newline="\n")

        argv = _build_vim_argv(resolved_vim, runner_script)
        run_cwd = str(cwd if cwd is not None else tdp)
        t0 = time.monotonic()
        proc = subprocess.run(
            argv,
            cwd=run_cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout_s,
        )
        elapsed_s = time.monotonic() - t0

        if not out_path.exists():
            return VimUnitBatchResult(
                ok=False,
                results={},
                returncode=proc.returncode,
                elapsed_s=elapsed_s,
                stdout=proc.stdout,
                stderr=proc.stderr,
            )

        raw = json.loads(out_path.read_text(encoding="utf-8").strip())
        all_ok = isinstance(raw, dict) and all(
            isinstance(entry, dict) and entry.get("ok") is True for entry in raw.values()
        )
        return VimUnitBatchResult(
            ok=all_ok,
            results=raw,
            returncode=proc.returncode,
            elapsed_s=elapsed_s,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )
