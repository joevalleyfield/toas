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
    case_dir = workdir / "stream_policy_persist"
    case_dir.mkdir(parents=True, exist_ok=True)
    session_path = case_dir / "session.md"
    session_path.write_text(
        "## TOAS:USER\n\n# local host policy persistence\n",
        encoding="utf-8",
        newline="\n",
    )
    session_quoted = vim_quote(session_path)
    lines = [
        "let g:toas_step_nonblocking = 1",
        "let g:toas_notice_enabled = 0",
        "let g:toas_transport_mode = 'local_host'",
        "let g:toas_step_lane_order = ['default']",
        "let g:toas_stream_policy_resubscribe_calls = 0",
        "function! g:ToasLocalHostStreamPolicyPersistRequest(op, payload, timeout_s) abort",
        "  if a:op ==# 'step_async'",
        "    return {'ok': v:true, 'payload': {'run_id': 'rpolicy1', 'status': 'running', 'stream_policy': {'thinking': v:true, 'prompt_progress': v:true}}}",
        "  endif",
        "  if a:op ==# 'watch'",
        "    return {'ok': v:true, 'payload': {'status': 'running', 'chunk': '', 'next_offset': 0, 'next_seq': 0, 'events': []}}",
        "  endif",
        "  throw 'unexpected op=' . a:op",
        "endfunction",
        "function! g:ToasLocalHostStreamPolicyPersistFrames(run_id, timeout_s) abort",
        "  let g:toas_stream_policy_resubscribe_calls += 1",
        "  if g:toas_stream_policy_resubscribe_calls == 1",
        "    return [",
        "          \\ {'ok': v:true, 'request_id': 'sub-p1', 'payload': {'kind': 'push_ack', 'run_id': a:run_id}},",
        "          \\ {'ok': v:true, 'request_id': 'sub-p1', 'payload': {'kind': 'push_event', 'run_id': a:run_id, 'event': {'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 1, 'payload': {'text': \"one-\"}}}},",
        "          \\ {'ok': v:true, 'request_id': 'sub-p1', 'payload': {'kind': 'push_complete', 'run_id': a:run_id, 'complete': v:false}},",
        "          \\ ]",
        "  endif",
        "  return [",
        "        \\ {'ok': v:true, 'request_id': 'sub-p2', 'payload': {'kind': 'push_ack', 'run_id': a:run_id}},",
        "        \\ {'ok': v:true, 'request_id': 'sub-p2', 'payload': {'kind': 'push_event', 'run_id': a:run_id, 'event': {'type': 'llm_delta', 'lane': 'llm_answer', 'phase': 'delta', 'seq': 2, 'payload': {'text': \"two\"}}}},",
        "        \\ {'ok': v:true, 'request_id': 'sub-p2', 'payload': {'kind': 'push_event', 'run_id': a:run_id, 'event': {'type': 'run_done', 'lane': 'run', 'phase': 'end', 'seq': 3, 'payload': {'status': 'succeeded'}}}},",
        "        \\ {'ok': v:true, 'request_id': 'sub-p2', 'payload': {'kind': 'push_complete', 'run_id': a:run_id, 'complete': v:true}},",
        "        \\ ]",
        "endfunction",
        "let g:ToasTestLocalHostRequestFn = function('g:ToasLocalHostStreamPolicyPersistRequest')",
        "let g:ToasTestLocalHostSubscribeFn = function('g:ToasLocalHostStreamPolicyPersistFrames')",
        f"execute 'edit ' . fnameescape('{session_quoted}')",
        "write",
        "call ToasStepAsync()",
        "call ToasWatch('rpolicy1', '--follow')",
        "let g:result = {",
        "      \\ 'run_id': get(g:, 'toas_active_run_id', ''),",
        "      \\ 'status': get(g:, 'toas_last_run_status', ''),",
        "      \\ 'error': get(g:, 'toas_last_error', ''),",
        "      \\ 'transport': get(g:, 'toas_last_step_transport', ''),",
        "      \\ 'text': join(getline(1, '$'), \"\\n\"),",
        "      \\ }",
    ]
    return VimUnitCase(name="stream_policy_persist", body=lines, cwd=case_dir)


def validate(result: dict[str, object]) -> bool:
    return (
        result.get("run_id") == "rpolicy1"
        and result.get("status") == "succeeded"
        and result.get("transport") == "local_host_async"
        and "one-\ntwo" in str(result.get("text", ""))
    )


def run(vim_bin: str, timeout_s: float) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="toas-vim-policy-persist-") as td:
        tdp = Path(td)
        batch = run_vim_unit_cases([build_case(tdp)], vim_bin=vim_bin, timeout_s=timeout_s, cwd=tdp)
    entry = batch.results.get("stream_policy_persist")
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
