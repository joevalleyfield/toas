from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from vim_terminal import EOF, spawn


def _vim_quote(path: Path) -> str:
    return path.as_posix().replace("'", "''")


def _run_vim_scenario(
    *, scenario: str, session_text: str, vim_body: list[str], vim_bin: str, timeout_s: float
) -> dict[str, object]:
    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix=f"toas-vim-tl-{scenario}-") as td:
        tdp = Path(td)
        session_path = tdp / "session.md"
        session_path.write_text(session_text, encoding="utf-8")
        out = tdp / "out.json"
        script = tdp / "script.vim"
        plugin_path = _vim_quote(root / "vim" / "plugin" / "toas.vim")
        host_python = _vim_quote(Path(sys.executable))
        host_session = _vim_quote(session_path)
        session_quoted = _vim_quote(session_path)
        out_path = _vim_quote(out)
        workdir = _vim_quote(tdp)
        script.write_text(
            "\n".join(
                [
                    "set nocompatible",
                    "set hidden",
                    "set noswapfile",
                    "set shortmess+=I",
                    f"execute 'source ' . fnameescape('{plugin_path}')",
                    f"let g:toas_workdir = '{workdir}'",
                    f"execute 'cd! ' . fnameescape('{workdir}')",
                    f"let g:ToasTestLocalHostStartCmd = ['{host_python}', '-m', 'toas', 'host', 'serve', '--session', '{host_session}', '--stdio-json']",
                    "let g:toas_step_nonblocking = 1",
                    "let g:toas_notice_enabled = 0",
                    "let g:toas_transport_mode = 'local_host'",
                    f"execute 'edit ' . fnameescape('{session_quoted}')",
                    "write",
                    *vim_body,
                    f"call writefile([json_encode(g:result)], '{out_path}')",
                    "qa!",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
        env["PYTHONPATH"] = os.pathsep.join([str(root / "src"), env.get("PYTHONPATH", "")])
        env["TOAS_RPC_MODE"] = "off"
        child = spawn(
            vim_bin,
            ["-Nu", "NONE", "-n", "-i", "NONE", "-S", script.as_posix()],
            cwd=str(tdp),
            env=env,
            encoding="utf-8",
            timeout=timeout_s,
        )
        child.expect(EOF)
        child.close()
        if not out.exists():
            return {
                "ok": False,
                "scenario": scenario,
                "stdout_tail": child.before[-1200:] if isinstance(child.before, str) else "",
            }
        result = json.loads(out.read_text(encoding="utf-8").strip())
        return {"ok": child.exitstatus == 0, "scenario": scenario, "result": result}


def run_scenario(name: str, vim_bin: str, timeout_s: float) -> dict[str, object]:
    py = Path(sys.executable).as_posix()

    if name == "double":
        # Scenario 1: <leader>t doubles time remaining on a 1s shell run sleeping 1.2s -> survives!
        return _run_vim_scenario(
            scenario="double",
            session_text=f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(1.2); print(\'vim-doubled-ok\')"\n```\n',
            vim_body=[
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:tl_deadline = reltimefloat(reltime()) + 3.0",
                "while reltimefloat(reltime()) < g:tl_deadline",
                "  call feedkeys('\\t', 'tx')",
                "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'doubled'",
                "    break",
                "  endif",
                "  sleep 50m",
                "endwhile",
                "let g:notice = get(g:, 'toas_last_time_limit_notice', '')",
                "let g:tl_res = get(g:, 'toas_last_time_limit_result', {})",
                "call ToasWatch(g:run_id, '--follow')",
                "let g:result = {'run_id': g:run_id, 'status': get(g:, 'toas_last_run_status', ''), 'notice': g:notice, 'tl': g:tl_res, 'text': join(getline(1, '$'), \"\\n\")}",
            ],
            vim_bin=vim_bin,
            timeout_s=timeout_s,
        )

    if name == "remove_and_cancel":
        # Scenario 2: <leader>T removes time limit on a 1s shell run sleeping 20s, then <leader>x cancels it!
        return _run_vim_scenario(
            scenario="remove_and_cancel",
            session_text=f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(20); print(\'never\')"\n```\n',
            vim_body=[
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:tl_deadline = reltimefloat(reltime()) + 3.0",
                "while reltimefloat(reltime()) < g:tl_deadline",
                "  call feedkeys('\\T', 'tx')",
                "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'removed'",
                "    break",
                "  endif",
                "  sleep 50m",
                "endwhile",
                "let g:notice = get(g:, 'toas_last_time_limit_notice', '')",
                "let g:tl_res = get(g:, 'toas_last_time_limit_result', {})",
                "sleep 1200m",
                "call feedkeys('\\x', 'tx')",
                "call ToasWatch(g:run_id, '--follow')",
                "let g:result = {'run_id': g:run_id, 'status': get(g:, 'toas_last_run_status', ''), 'notice': g:notice, 'tl': g:tl_res, 'text': join(getline(1, '$'), \"\\n\")}",
            ],
            vim_bin=vim_bin,
            timeout_s=timeout_s,
        )

    if name == "already_timed_out":
        # Scenario 3: already timed out -> <leader>t reports already timed out and leaves buffer intact.
        return _run_vim_scenario(
            scenario="already_timed_out",
            session_text=f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(5)"\n```\n',
            vim_body=[
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "call ToasWatch(g:run_id, '--follow')",
                "let g:before_text = join(getline(1, '$'), \"\\n\")",
                "call feedkeys('\\t', 'tx')",
                "let g:after_text = join(getline(1, '$'), \"\\n\")",
                "let g:result = {'run_id': g:run_id, 'status': get(g:, 'toas_last_run_status', ''), 'notice': get(g:, 'toas_last_time_limit_notice', ''), 'tl': get(g:, 'toas_last_time_limit_result', {}), 'before': g:before_text, 'after': g:after_text}",
            ],
            vim_bin=vim_bin,
            timeout_s=timeout_s,
        )

    if name == "unlimited":
        # Scenario 4: unlimited user $ shell -> <leader>t reports no time limit; after exit reports already succeeded.
        return _run_vim_scenario(
            scenario="unlimited_user_shell",
            session_text=f'## TOAS:USER\n\n$ "{py}" -c "import time; time.sleep(0.6); print(\'unlimited-ok\')"\n',
            vim_body=[
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:tl_deadline = reltimefloat(reltime()) + 3.0",
                "while reltimefloat(reltime()) < g:tl_deadline",
                "  call feedkeys('\\t', 'tx')",
                "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'no_time_limit'",
                "    break",
                "  endif",
                "  sleep 50m",
                "endwhile",
                "let g:mid_notice = get(g:, 'toas_last_time_limit_notice', '')",
                "let g:mid_tl = get(g:, 'toas_last_time_limit_result', {})",
                "call ToasWatch(g:run_id, '--follow')",
                "call feedkeys('\\T', 'tx')",
                "let g:result = {'run_id': g:run_id, 'status': get(g:, 'toas_last_run_status', ''), 'mid_notice': g:mid_notice, 'mid_tl': g:mid_tl, 'after_notice': get(g:, 'toas_last_time_limit_notice', ''), 'after_tl': get(g:, 'toas_last_time_limit_result', {})}",
            ],
            vim_bin=vim_bin,
            timeout_s=timeout_s,
        )

    raise ValueError(f"unknown scenario: {name}")


def run(vim_bin: str, timeout_s: float) -> dict[str, object]:
    results = {
        name: run_scenario(name, vim_bin, timeout_s)
        for name in ("double", "remove_and_cancel", "already_timed_out", "unlimited")
    }
    ok = all(bool(item.get("ok")) for item in results.values())
    return {"ok": ok, **results}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vim-bin", default="vim")
    ap.add_argument("--timeout-s", type=float, default=25.0)
    ap.add_argument(
        "--scenario",
        choices=("all", "double", "remove_and_cancel", "already_timed_out", "unlimited"),
        default="all",
    )
    ns = ap.parse_args()
    out = (
        run(ns.vim_bin, ns.timeout_s)
        if ns.scenario == "all"
        else run_scenario(ns.scenario, ns.vim_bin, ns.timeout_s)
    )
    print(json.dumps(out, sort_keys=True))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
