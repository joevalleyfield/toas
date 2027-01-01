from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_VIM_DIR = str(Path(__file__).resolve().parent / "vim")
if _VIM_DIR not in sys.path:
    sys.path.insert(0, _VIM_DIR)

import vim_plugin_real_host_smoke as _smoke_driver  # noqa: E402
from fast_toas_cmd import get_fast_toas_cmd  # noqa: E402


def test_real_host_plugin_surface_smoke():
    payload = _smoke_driver.run("vim", 45.0 if sys.platform == "win32" else 20.0)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert isinstance(result, dict)
    assert result["run_id"] != ""
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "hello from fake llm" in result["text"]


@pytest.fixture(scope="module")
def _manual_follow_results(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, dict[str, str]]:
    """Run both direct-subscribe and fallback-poll manual-follow cases in one Vim + host."""
    root = Path(__file__).resolve().parents[1]
    base = tmp_path_factory.mktemp("manual-follow")
    runner = Path(sys.executable).as_posix()
    cmd_line = (
        f'## TOAS:USER\n\n$ "{runner}" -c "import time; print(\'first\',flush=True); '
        "time.sleep(0.03); print('second')\"\n"
    )
    direct_session = base / "direct.md"
    fallback_session = base / "fallback.md"
    direct_session.write_text(cmd_line, encoding="utf-8")
    fallback_session.write_text(cmd_line, encoding="utf-8")

    (base / "watch.vim").write_text(
        """set nocompatible hidden noswapfile
let &rtp = $TOAS_TEST_REPO . '/vim,' . &rtp
runtime plugin/toas.vim
let g:toas_workdir = getcwd()
let g:ToasTestLocalHostStartCmd = [$TOAS_TEST_PYTHON, '-m', 'toas', 'host', 'serve', '--session', 'direct.md', '--stdio-json'] + (has('win32unix') ? [] : ['--owner-pid', string(getpid())])
let g:toas_transport_mode = 'local_host'
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
let g:toas_watch_poll_sleep_ms = 5

" Kick off both shell runs concurrently on the shared local host.
edit direct.md
let g:buf_direct = bufnr('%')
ToasStepAsync
let g:rid_direct = g:toas_active_run_id

edit fallback.md
let g:buf_fallback = bufnr('%')
ToasStepAsync
let g:rid_fallback = g:toas_active_run_id

" Case 1: direct local_host subscribe (fallback=False)
execute 'buffer ' . g:buf_direct
let g:toas_active_run_id = g:rid_direct
call ToasWatch(g:rid_direct, '--follow')
call writefile([g:rid_direct, g:toas_last_run_status], 'run_direct')
write

" Case 2: subscribe throws -> poll fallback (fallback=True)
execute 'buffer ' . g:buf_fallback
let g:toas_active_run_id = g:rid_fallback
function! g:Fallback(run_id, timeout_s) abort
  throw 'local_host unavailable'
endfunction
let g:ToasTestLocalHostSubscribeFn = function('g:Fallback')
call ToasWatch(g:rid_fallback, '--follow')
call writefile([g:rid_fallback, g:toas_last_run_status], 'run_fallback')
write
qa!
""",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "TOAS_TEST_REPO": root.as_posix(),
        "TOAS_TEST_PYTHON": sys.executable,
        "TOAS_STREAM_STDOUT": "1",
        "TOAS_RPC_MODE": "off",
        "HOME": str(base),
        "USERPROFILE": str(base),
    }
    vim_bin = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    result = subprocess.run(
        [vim_bin, "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", "watch.vim"],
        cwd=base,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=45 if sys.platform == "win32" else 20,
    )
    assert result.returncode == 0, result.stderr

    fast_cmd = get_fast_toas_cmd()
    outcomes: dict[bool, dict[str, str]] = {}
    for fallback, sess_path, run_file in (
        (False, direct_session, base / "run_direct"),
        (True, fallback_session, base / "run_fallback"),
    ):
        run_id, status = run_file.read_text(encoding="utf-8").splitlines()
        recovered = subprocess.check_output(
            [*fast_cmd, "recover", run_id, "--session", str(sess_path)],
            cwd=base,
            env=env,
            text=True,
            timeout=10,
        )
        outcomes[fallback] = {
            "status": status,
            "recovered": recovered,
            "disk": sess_path.read_text(encoding="utf-8"),
        }
    return outcomes


@pytest.mark.parametrize("fallback", [False, True])
def test_manual_follow_saves_the_recoverable_shell_projection(_manual_follow_results, fallback):
    outcome = _manual_follow_results[fallback]
    assert outcome["status"] == "succeeded"
    assert "first\nsecond" in outcome["recovered"]
    assert outcome["disk"] == outcome["recovered"]


def test_host_exit_during_silence_keeps_run_and_marks_last_producer_stale(tmp_path):
    root = Path(__file__).resolve().parents[1]
    (tmp_path / "session.md").write_text("## TOAS:USER\n\nhello\n")
    (tmp_path / "host.py").write_text(
        """import json, sys
def reply(request, payload):
    print(json.dumps({"request_id": request["request_id"], "ok": True, "payload": payload}), flush=True)

request = json.loads(sys.stdin.readline())
reply(request, {"run_id": "lost", "status": "running"})
request = json.loads(sys.stdin.readline())
reply(request, {"kind": "push_ack", "run_id": "lost"})
reply(request, {"kind": "push_event", "run_id": "lost", "event": {
    "type": "llm_delta", "lane": "llm_answer", "phase": "delta", "seq": 1, "payload": {"text": "begin "}}})
reply(request, {"kind": "push_complete", "run_id": "lost", "complete": False,
    "observer": {"kind": "host", "transport": "open", "complete_reason": "request_deadline"},
    "health": {"schema": "activity_health.v0", "state": "progressing", "severity": "info",
        "phase": "llm_answer", "reason": "recent_activity", "idle_ms": 10, "event_seq": 1,
        "events_seen": 1, "output_bytes": 6, "answer_bytes": 6}})
sys.stdin.readline()
""",
    )
    (tmp_path / "trial.vim").write_text(
        """set nocompatible hidden noswapfile
let &rtp = $TOAS_TEST_REPO . '/vim,' . &rtp
runtime plugin/toas.vim
let g:toas_workdir = getcwd()
let g:ToasTestLocalHostStartCmd = [$TOAS_TEST_PYTHON, 'host.py']
let g:toas_transport_mode = 'local_host'
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
let g:toas_watch_poll_sleep_ms = 5
edit session.md
ToasStep
let g:deadline = reltime()
while reltimefloat(reltime(g:deadline)) < 5.0
  sleep 5m
  if execute('ToasWatchHealth') =~# 'transport=lost'
    break
  endif
endwhile
call writefile([trim(execute('ToasWatchHealth'))] + getline(1, '$'), 'out')
qa!
""",
    )
    vim_bin = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    result = subprocess.run(
        [vim_bin, "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", "trial.vim"],
        cwd=tmp_path,
        env={
            **os.environ,
            "TOAS_TEST_REPO": root.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    health, *transcript = (tmp_path / "out").read_text().splitlines()
    assert "transport=lost" in health
    assert "transport_loss=1 transport_recovery=0 terminal=0" in health
    assert "producer=progressing(info)" in health
    assert "producer_stale=1" in health
    assert "toas board --local" in health
    assert "## TOAS:RUN lost" in transcript
    assert "hello" in transcript
    assert "begin " in transcript


def test_vim_local_host_passes_owner_pid_and_releases_host_on_exit(tmp_path):
    import json
    import time

    from toas.runtime.process_liveness import is_pid_running

    root = Path(__file__).resolve().parents[1]
    (tmp_path / "session.md").write_text("## TOAS:USER\n\nhello\n", encoding="utf-8")
    (tmp_path / "check.vim").write_text(
        """set nocompatible hidden noswapfile
let &rtp = $TOAS_TEST_REPO . '/vim,' . &rtp
runtime plugin/toas.vim
let g:toas_workdir = getcwd()
let g:toas_cmd = [$TOAS_TEST_PYTHON, '-m', 'toas.cli']
let g:toas_transport_mode = 'local_host'
let g:toas_notice_enabled = 0
edit session.md
call ToasHostStart()
let s:info = {
      \\ 'vim_pid': getpid(),
      \\ 'host_pid': str2nr(trim(execute('ToasHostPid'))),
      \\ 'dbg': trim(execute('ToasHostDebug')),
      \\ 'win32unix': has('win32unix'),
      \\ }
call writefile([json_encode(s:info)], 'out.json')
qa!
""",
        encoding="utf-8",
    )
    src_root = str(root / "src")
    existing_pp = os.environ.get("PYTHONPATH", "")
    env = {
        **os.environ,
        "TOAS_TEST_REPO": root.as_posix(),
        "TOAS_TEST_PYTHON": sys.executable,
        "TOAS_RPC_MODE": "off",
        "PYTHONPATH": f"{src_root}{os.pathsep}{existing_pp}" if existing_pp else src_root,
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
    }
    vim_bin = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
    result = subprocess.run(
        [vim_bin, "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", "check.vim"],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    info = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    host_pid = int(info["host_pid"])
    assert int(info["vim_pid"]) > 0
    assert host_pid > 0
    assert "'--stdio-json'" in info["dbg"]
    if not info["win32unix"]:
        assert f"'--owner-pid', '{info['vim_pid']}'" in info["dbg"]

    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and is_pid_running(host_pid):
            time.sleep(0.02)
        assert not is_pid_running(host_pid), f"host {host_pid} survived Vim exit"
    finally:
        if is_pid_running(host_pid):
            try:
                os.kill(host_pid, 9)
            except OSError:
                pass
