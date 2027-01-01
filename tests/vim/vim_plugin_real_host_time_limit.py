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


def _run_vim_script(
    *,
    prefix: str,
    sessions: dict[str, str],
    host_session_key: str,
    vim_body: list[str],
    vim_bin: str,
    timeout_s: float,
) -> dict[str, object]:
    root = Path(__file__).resolve().parents[2]
    with tempfile.TemporaryDirectory(prefix=prefix) as td:
        tdp = Path(td)
        session_paths: dict[str, Path] = {}
        for key, text in sessions.items():
            path = tdp / f"{key}.md"
            path.write_text(text, encoding="utf-8")
            session_paths[key] = path
        out = tdp / "out.json"
        script = tdp / "script.vim"
        plugin_path = _vim_quote(root / "vim" / "plugin" / "toas.vim")
        host_python = _vim_quote(Path(sys.executable))
        host_session = _vim_quote(session_paths[host_session_key])
        out_path = _vim_quote(out)
        workdir = _vim_quote(tdp)
        path_vars = [
            f"let g:sess_{key} = '{_vim_quote(path)}'" for key, path in session_paths.items()
        ]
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
                    f"let g:ToasTestLocalHostStartCmd = ['{host_python}', '-m', 'toas', 'host', 'serve', '--session', '{host_session}', '--stdio-json'] + (has('win32unix') ? [] : ['--owner-pid', string(getpid())])",
                    "let g:toas_step_nonblocking = 1",
                    "let g:toas_notice_enabled = 0",
                    "let g:toas_transport_mode = 'local_host'",
                    *path_vars,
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
                "stdout_tail": child.before[-1200:] if isinstance(child.before, str) else "",
            }
        result = json.loads(out.read_text(encoding="utf-8").strip())
        return {"ok": child.exitstatus == 0, "result": result}


def run_scenario(name: str, vim_bin: str, timeout_s: float) -> dict[str, object]:
    py = Path(sys.executable).as_posix()

    if name == "double":
        # Scenario 1: <leader>t doubles time remaining on a shell run sleeping past timeout -> survives!
        tl_s, sleep_s = (5, 3.5) if sys.platform == "win32" else (1, 1.05)
        res = _run_vim_script(
            prefix="toas-vim-tl-double-",
            sessions={
                "session": f'## TOAS:USER\n\n```sh exec timeout_s={tl_s}\n"{py}" -c "import time; time.sleep({sleep_s}); print(\'vim-doubled-ok\')"\n```\n'
            },
            host_session_key="session",
            vim_body=[
                "execute 'edit ' . fnameescape(g:sess_session)",
                "write",
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:tl_deadline = reltimefloat(reltime()) + 5.0",
                "while reltimefloat(reltime()) < g:tl_deadline",
                "  call feedkeys('\\t', 'tx')",
                "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'doubled'",
                "    break",
                "  endif",
                "  sleep 20m",
                "endwhile",
                "let g:notice = get(g:, 'toas_last_time_limit_notice', '')",
                "let g:tl_res = get(g:, 'toas_last_time_limit_result', {})",
                "call ToasWatch(g:run_id, '--follow')",
                "let g:result = {'run_id': g:run_id, 'status': get(g:, 'toas_last_run_status', ''), 'notice': g:notice, 'tl': g:tl_res, 'text': join(getline(1, '$'), \"\\n\")}",
            ],
            vim_bin=vim_bin,
            timeout_s=timeout_s,
        )
        return {"scenario": name, **res}

    if name == "remove_and_cancel":
        # Scenario 2: <leader>T removes time limit on a 1s shell run sleeping 20s, then <leader>x cancels it!
        res = _run_vim_script(
            prefix="toas-vim-tl-remove-",
            sessions={
                "session": f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(20); print(\'never\')"\n```\n'
            },
            host_session_key="session",
            vim_body=[
                "execute 'edit ' . fnameescape(g:sess_session)",
                "write",
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:tl_deadline = reltimefloat(reltime()) + 5.0",
                "while reltimefloat(reltime()) < g:tl_deadline",
                "  call feedkeys('\\T', 'tx')",
                "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'removed'",
                "    break",
                "  endif",
                "  sleep 20m",
                "endwhile",
                "let g:notice = get(g:, 'toas_last_time_limit_notice', '')",
                "let g:tl_res = get(g:, 'toas_last_time_limit_result', {})",
                "sleep 1150m",
                "call feedkeys('\\x', 'tx')",
                "call ToasWatch(g:run_id, '--follow')",
                "let g:result = {'run_id': g:run_id, 'status': get(g:, 'toas_last_run_status', ''), 'notice': g:notice, 'tl': g:tl_res, 'text': join(getline(1, '$'), \"\\n\")}",
            ],
            vim_bin=vim_bin,
            timeout_s=timeout_s,
        )
        return {"scenario": name, **res}

    if name == "already_timed_out":
        # Scenario 3: already timed out -> <leader>t reports already timed out and leaves buffer intact.
        res = _run_vim_script(
            prefix="toas-vim-tl-timeout-",
            sessions={
                "session": f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(5)"\n```\n'
            },
            host_session_key="session",
            vim_body=[
                "execute 'edit ' . fnameescape(g:sess_session)",
                "write",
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
        return {"scenario": name, **res}

    if name == "unlimited":
        # Scenario 4: unlimited user $ shell -> <leader>t reports no time limit; after exit reports already succeeded.
        res = _run_vim_script(
            prefix="toas-vim-tl-unlimited-",
            sessions={
                "session": f'## TOAS:USER\n\n$ "{py}" -c "import time; time.sleep(0.5); print(\'unlimited-ok\')"\n'
            },
            host_session_key="session",
            vim_body=[
                "execute 'edit ' . fnameescape(g:sess_session)",
                "write",
                "call ToasStepAsync()",
                "let g:run_id = get(g:, 'toas_active_run_id', '')",
                "let g:tl_deadline = reltimefloat(reltime()) + 5.0",
                "while reltimefloat(reltime()) < g:tl_deadline",
                "  call feedkeys('\\t', 'tx')",
                "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'no_time_limit'",
                "    break",
                "  endif",
                "  sleep 20m",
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
        return {"scenario": name, **res}

    raise ValueError(f"unknown scenario: {name}")


def run(vim_bin: str, timeout_s: float) -> dict[str, object]:
    """Admit overlapping runs and check each active shell in one Vim + one host."""
    py = Path(sys.executable).as_posix()
    tl_s, sleep_s = (3, 2.8) if sys.platform == "win32" else (1, 1.05)
    res = _run_vim_script(
        prefix="toas-vim-tl-all-",
        sessions={
            "double": f'## TOAS:USER\n\n```sh exec timeout_s={tl_s}\n"{py}" -c "import time; time.sleep({sleep_s}); print(\'vim-doubled-ok\')"\n```\n',
            "remove": f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(20); print(\'never\')"\n```\n',
            "timeout": f'## TOAS:USER\n\n```sh exec timeout_s=1\n"{py}" -c "import time; time.sleep(5)"\n```\n',
            "unlimited": f'## TOAS:USER\n\n$ "{py}" -c "import time; time.sleep(0.5); print(\'unlimited-ok\')"\n',
        },
        host_session_key="double",
        vim_body=[
            # 1) Kick off double and immediately press <leader>t until doubled.
            "execute 'edit ' . fnameescape(g:sess_double)",
            "let g:buf_double = bufnr('%')",
            "write",
            "call ToasStepAsync()",
            "let g:rid_double = get(g:, 'toas_active_run_id', '')",
            "let g:tl_deadline = reltimefloat(reltime()) + 5.0",
            "while reltimefloat(reltime()) < g:tl_deadline",
            "  call feedkeys('\\t', 'tx')",
            "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'doubled'",
            "    break",
            "  endif",
            "  sleep 20m",
            "endwhile",
            "let g:double_notice = get(g:, 'toas_last_time_limit_notice', '')",
            "let g:double_tl = get(g:, 'toas_last_time_limit_result', {})",
            # 2) Kick off remove_and_cancel and immediately press <leader>T until removed.
            "execute 'edit ' . fnameescape(g:sess_remove)",
            "let g:buf_remove = bufnr('%')",
            "write",
            "call ToasStepAsync()",
            "let g:rid_remove = get(g:, 'toas_active_run_id', '')",
            "let g:remove_t0 = reltime()",
            "let g:tl_deadline = reltimefloat(reltime()) + 5.0",
            "while reltimefloat(reltime()) < g:tl_deadline",
            "  call feedkeys('\\T', 'tx')",
            "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'removed'",
            "    break",
            "  endif",
            "  sleep 20m",
            "endwhile",
            "let g:remove_notice = get(g:, 'toas_last_time_limit_notice', '')",
            "let g:remove_tl = get(g:, 'toas_last_time_limit_result', {})",
            # 3) Queue the shell that will time out after 1s.
            "execute 'edit ' . fnameescape(g:sess_timeout)",
            "let g:buf_timeout = bufnr('%')",
            "write",
            "call ToasStepAsync()",
            "let g:rid_timeout = get(g:, 'toas_active_run_id', '')",
            # 4) Queue the unlimited user $ shell before cancelling the running shell.
            "execute 'edit ' . fnameescape(g:sess_unlimited)",
            "let g:buf_unlimited = bufnr('%')",
            "write",
            "call ToasStepAsync()",
            "let g:rid_unlimited = get(g:, 'toas_active_run_id', '')",
            # Wait until remove_and_cancel has survived past its original 1s timeout.
            "while reltimefloat(reltime(g:remove_t0)) < 1.15",
            "  sleep 20m",
            "endwhile",
            # Finalize 2) remove_and_cancel via <leader>x.
            "execute 'buffer ' . g:buf_remove",
            "let g:toas_active_run_id = g:rid_remove",
            "call feedkeys('\\x', 'tx')",
            "call ToasWatch(g:rid_remove, '--follow')",
            "let g:res_remove = {'run_id': g:rid_remove, 'status': get(g:, 'toas_last_run_status', ''), 'notice': g:remove_notice, 'tl': g:remove_tl, 'text': join(getline(1, '$'), \"\\n\")}",
            # Both requests were admitted while the remove scenario was active.
            # Probe the next shell once the cancelled run releases the host.
            "execute 'buffer ' . g:buf_unlimited",
            "let g:toas_active_run_id = g:rid_unlimited",
            "let g:tl_deadline = reltimefloat(reltime()) + 5.0",
            "while reltimefloat(reltime()) < g:tl_deadline",
            "  call feedkeys('\\t', 'tx')",
            "  if get(get(g:, 'toas_last_time_limit_result', {}), 'outcome', '') ==# 'no_time_limit'",
            "    break",
            "  endif",
            "  sleep 20m",
            "endwhile",
            "let g:unlim_mid_notice = get(g:, 'toas_last_time_limit_notice', '')",
            "let g:unlim_mid_tl = get(g:, 'toas_last_time_limit_result', {})",
            # Finalize 1) double.
            "execute 'buffer ' . g:buf_double",
            "let g:toas_active_run_id = g:rid_double",
            "call ToasWatch(g:rid_double, '--follow')",
            "let g:res_double = {'run_id': g:rid_double, 'status': get(g:, 'toas_last_run_status', ''), 'notice': g:double_notice, 'tl': g:double_tl, 'text': join(getline(1, '$'), \"\\n\")}",
            # Finalize 3) already_timed_out.
            "execute 'buffer ' . g:buf_timeout",
            "let g:toas_active_run_id = g:rid_timeout",
            "call ToasWatch(g:rid_timeout, '--follow')",
            "let g:before_text = join(getline(1, '$'), \"\\n\")",
            "call feedkeys('\\t', 'tx')",
            "let g:after_text = join(getline(1, '$'), \"\\n\")",
            "let g:res_timeout = {'run_id': g:rid_timeout, 'status': get(g:, 'toas_last_run_status', ''), 'notice': get(g:, 'toas_last_time_limit_notice', ''), 'tl': get(g:, 'toas_last_time_limit_result', {}), 'before': g:before_text, 'after': g:after_text}",
            # Finalize 4) unlimited.
            "execute 'buffer ' . g:buf_unlimited",
            "let g:toas_active_run_id = g:rid_unlimited",
            "call ToasWatch(g:rid_unlimited, '--follow')",
            "call feedkeys('\\T', 'tx')",
            "let g:res_unlimited = {'run_id': g:rid_unlimited, 'status': get(g:, 'toas_last_run_status', ''), 'mid_notice': g:unlim_mid_notice, 'mid_tl': g:unlim_mid_tl, 'after_notice': get(g:, 'toas_last_time_limit_notice', ''), 'after_tl': get(g:, 'toas_last_time_limit_result', {})}",
            "let g:result = {'double': g:res_double, 'remove_and_cancel': g:res_remove, 'already_timed_out': g:res_timeout, 'unlimited': g:res_unlimited}",
        ],
        vim_bin=vim_bin,
        timeout_s=timeout_s,
    )
    if not res.get("ok"):
        return res
    results = res["result"]
    assert isinstance(results, dict)
    return {
        "ok": True,
        **{k: {"ok": True, "scenario": k, "result": v} for k, v in results.items()},
    }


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
