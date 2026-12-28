from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_real_host_plugin_surface_smoke():
    root = Path(__file__).resolve().parents[1]
    script = root / "tests" / "vim" / "vim_plugin_real_host_smoke.py"
    proc = subprocess.run(
        [sys.executable, str(script), "--vim-bin", "vim", "--timeout-s", "20"],
        cwd=str(root),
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


@pytest.mark.parametrize("fallback", [False, True])
def test_manual_follow_saves_the_recoverable_shell_projection(tmp_path, fallback):
    root = Path(__file__).resolve().parents[1]
    session = tmp_path / "session.md"
    runner = Path(sys.executable).as_posix()
    session.write_text(
        f'## TOAS:USER\n\n$ "{runner}" -c "import time; print(\'first\',flush=True); '
        "time.sleep(0.4); print('second')\"\n",
        encoding="utf-8",
    )
    (tmp_path / "watch.vim").write_text(
        """set nocompatible hidden noswapfile
let &rtp = $TOAS_TEST_REPO . '/vim,' . &rtp
runtime plugin/toas.vim
let g:toas_workdir = getcwd()
let g:ToasTestLocalHostStartCmd = [$TOAS_TEST_PYTHON, '-m', 'toas', 'host', 'serve', '--session', 'session.md', '--stdio-json']
let g:toas_transport_mode = 'local_host'
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
edit session.md
ToasStepAsync
if $TOAS_TEST_POLL ==# '1'
  function! g:Fallback(run_id, timeout_s) abort
    throw 'local_host unavailable'
  endfunction
  let g:ToasTestLocalHostSubscribeFn = function('g:Fallback')
endif
call ToasWatch(g:toas_active_run_id, '--follow')
call writefile([g:toas_active_run_id, g:toas_last_run_status], 'run')
write
qa!
""",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "TOAS_TEST_REPO": root.as_posix(),
        "TOAS_TEST_PYTHON": sys.executable,
        "TOAS_TEST_POLL": str(int(fallback)),
        "TOAS_STREAM_STDOUT": "1",
        "TOAS_RPC_MODE": "off",
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
    }
    result = subprocess.run(
        ["vim", "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", "watch.vim"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
    run_id, status = (tmp_path / "run").read_text().splitlines()
    assert status == "succeeded"
    recovered = subprocess.check_output(
        [sys.executable, "-m", "toas", "recover", run_id, "--session", str(session)],
        cwd=tmp_path,
        env=env,
        text=True,
        timeout=10,
    )
    assert "first\nsecond" in recovered
    assert session.read_text(encoding="utf-8") == recovered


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
edit session.md
ToasStep
let g:deadline = reltime()
while reltimefloat(reltime(g:deadline)) < 5.0
  sleep 20m
  if execute('ToasWatchHealth') =~# 'transport=lost'
    break
  endif
endwhile
call writefile([trim(execute('ToasWatchHealth'))] + getline(1, '$'), 'out')
qa!
""",
    )
    result = subprocess.run(
        ["vim", "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", "trial.vim"],
        cwd=tmp_path,
        env={
            **os.environ,
            "TOAS_TEST_REPO": root.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
            "HOME": str(tmp_path),
            "USERPROFILE": str(tmp_path),
        },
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
