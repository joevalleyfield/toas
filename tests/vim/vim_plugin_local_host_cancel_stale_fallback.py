from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

_VIM_DIR = Path(__file__).resolve().parent
if str(_VIM_DIR) not in sys.path:
    sys.path.insert(0, str(_VIM_DIR))

from vim_unit_runner import VimUnitCase, repo_root, run_vim_unit_cases, vim_quote  # noqa: E402


def build_case(workdir: Path) -> VimUnitCase:
    root = repo_root()
    case_dir = workdir / "cancel_stale_fallback"
    case_dir.mkdir(parents=True, exist_ok=True)
    plugin_path = vim_quote(root / "vim" / "plugin" / "toas.vim")
    host_path = vim_quote(root / "tests" / "vim" / "local_host_cancel_stale_fallback_host.py")
    lines = [
        "let g:toas_notice_enabled = 0",
        "let g:toas_transport_mode = 'local_host'",
        f"let g:ToasTestLocalHostStartCmd = ['{vim_quote(Path(sys.executable))}', '{host_path}']",
        f"execute 'source ' . fnameescape('{plugin_path}')",
        "let g:toas_sid = ''",
        "for g:script_line in split(execute('scriptnames'), \"\\n\")",
        "  if g:script_line =~# 'toas\\.vim$'",
        "    let g:toas_sid = '<SNR>' . matchstr(g:script_line, '^\\s*\\zs\\d\\+\\ze:') . '_'",
        "  endif",
        "endfor",
        "let g:result = {'ok': v:false, 'exception': '', 'response': {}}",
        "try",
        "  let Request = function(g:toas_sid . 'toas_local_host_request')",
        "  let g:result.response = call(Request, ['cancel', {'run_id': 'rfallback123', 'workdir': getcwd()}, 0.25])",
        "catch",
        "  let g:result.ok = v:true",
        "  let g:result.exception = v:exception",
        "endtry",
    ]
    return VimUnitCase(
        name="cancel_stale_fallback",
        body=lines,
        source_plugin=False,
        cwd=case_dir,
    )


def validate(result: dict[str, object]) -> bool:
    return result.get("ok") is True and "empty or partial local_host response" in str(
        result.get("exception", "")
    )


def run(vim_bin: str, timeout_s: float) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="toas-vim-cancel-stale-fallback-") as td:
        tdp = Path(td)
        batch = run_vim_unit_cases([build_case(tdp)], vim_bin=vim_bin, timeout_s=timeout_s, cwd=tdp)
    entry = batch.results.get("cancel_stale_fallback")
    if (
        not isinstance(entry, dict)
        or not entry.get("ok")
        or not isinstance(entry.get("result"), dict)
    ):
        return {
            "ok": False,
            "result": entry.get("result") if isinstance(entry, dict) else None,
            "stdout_tail": batch.stdout[-1200:],
            "stderr_tail": batch.stderr[-1200:],
        }
    result = entry["result"]
    return {"ok": validate(result), "result": result}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vim-bin", default="vim")
    ap.add_argument("--timeout-s", type=float, default=12.0)
    ns = ap.parse_args()
    out = run(ns.vim_bin, ns.timeout_s)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
