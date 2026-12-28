from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

_VIM_DIR = Path(__file__).resolve().parent
if str(_VIM_DIR) not in sys.path:
    sys.path.insert(0, str(_VIM_DIR))

from vim_unit_runner import VimUnitCase, run_vim_unit_cases, vim_quote  # noqa: E402


def build_case(workdir: Path) -> VimUnitCase:
    case_dir = workdir / "cancel_terminality"
    case_dir.mkdir(parents=True, exist_ok=True)
    session_path = case_dir / "session.md"
    session_path.write_text("## TOAS:USER\n\nhello\n", encoding="utf-8", newline="\n")
    session_quoted = vim_quote(session_path)
    lines = [
        "let g:toas_step_nonblocking = 1",
        "let g:toas_notice_enabled = 0",
        "let g:toas_transport_mode = 'local_host'",
        "function! g:ToasLocalHostCancelTerminalRequest(op, payload, timeout_s) abort",
        "  if a:op ==# 'step_async'",
        "    return {'ok': v:true, 'payload': {'run_id': 'rcancel123', 'status': 'running', 'stream_policy': {}}}",
        "  endif",
        "  if a:op ==# 'watch'",
        "    return {'ok': v:true, 'payload': {'status': 'running', 'chunk': '', 'next_offset': 0, 'next_seq': 0, 'events': []}}",
        "  endif",
        "  if a:op ==# 'cancel'",
        "    return {'ok': v:true, 'payload': {'run_id': 'rcancel123', 'status': 'cancelling'}}",
        "  endif",
        "  throw 'unexpected op: ' . a:op",
        "endfunction",
        "function! g:ToasLocalHostCancelTerminalSubscribe(run_id, timeout_s) abort",
        "  return [",
        "        \\ {'ok': v:true, 'request_id': 'sub-term', 'payload': {'kind': 'push_ack', 'run_id': a:run_id}},",
        "        \\ {'ok': v:true, 'request_id': 'sub-term', 'payload': {'kind': 'push_event', 'run_id': a:run_id, 'event': {'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': 'waiting'}}}},",
        "        \\ {'ok': v:true, 'request_id': 'sub-term', 'payload': {'kind': 'push_event', 'run_id': a:run_id, 'event': {'lane': 'llm_answer', 'phase': 'end', 'seq': 2, 'payload': {'status': 'cancelled', 'error': 'cancel timed out; forced termination'}}}},",
        "        \\ {'ok': v:true, 'request_id': 'sub-term', 'payload': {'kind': 'push_complete', 'run_id': a:run_id, 'complete': v:true}},",
        "        \\ ]",
        "endfunction",
        "let g:ToasTestLocalHostRequestFn = function('g:ToasLocalHostCancelTerminalRequest')",
        "let g:ToasTestLocalHostSubscribeFn = function('g:ToasLocalHostCancelTerminalSubscribe')",
        f"execute 'edit ' . fnameescape('{session_quoted}')",
        "write",
        "call ToasStepAsync()",
        "call ToasWatch('rcancel123', '--follow')",
        "let g:result = {",
        "      \\ 'run_id': get(g:, 'toas_active_run_id', ''),",
        "      \\ 'status': get(g:, 'toas_last_run_status', ''),",
        "      \\ 'error': get(g:, 'toas_last_error', ''),",
        "      \\ 'transport': get(g:, 'toas_last_step_transport', ''),",
        "      \\ 'text': join(getline(1, '$'), \"\\n\"),",
        "      \\ }",
    ]
    return VimUnitCase(name="cancel_terminality", body=lines, cwd=case_dir)


def validate(result: dict[str, object]) -> bool:
    return (
        result.get("run_id") == "rcancel123"
        and result.get("status") == "cancelled"
        and result.get("transport") == "local_host_async"
        and "waiting" in str(result.get("text", ""))
    )


def run(vim_bin: str, timeout_s: float) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="toas-vim-cancel-term-") as td:
        tdp = Path(td)
        batch = run_vim_unit_cases([build_case(tdp)], vim_bin=vim_bin, timeout_s=timeout_s, cwd=tdp)
    entry = batch.results.get("cancel_terminality")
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
