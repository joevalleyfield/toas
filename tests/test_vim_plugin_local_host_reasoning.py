from __future__ import annotations

import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest


def test_local_host_reasoning_renders_thinking_block_in_plugin_surface():
    root = Path(__file__).resolve().parents[1]
    script = root / "tests" / "vim" / "vim_plugin_local_host_reasoning.py"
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
    assert "## TOAS:THINKING" in result["text"]
    assert "Contemplating this" in result["text"]
    assert "## /TOAS:THINKING" in result["text"]
    assert "final answer" in result["text"]


@pytest.mark.parametrize("manual_watch", [False, True])
def test_vim_state_rejection_projects_an_editable_retry(tmp_path, manual_watch):
    root = Path(__file__).resolve().parents[1]
    session = tmp_path / "session.md"
    session.write_text("## TOAS:STATE/1\n\nstate: {goal: Repair the response}\n")
    rejected = (
        "Invalid response. " * 20
        + "\n/done\n/approve\n/sync\n/infer-from missing\nRejected response ends here."
    )
    corrected = '{"state_patch":{"repaired":true},"tool_calls":[]}'
    packets = []

    class ModelHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            packets.append(json.loads(request["messages"][-1]["content"]))
            delta = {"content": rejected if len(packets) == 1 else corrected}
            chunk = {
                "id": "state-repair",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "fixture",
                "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
            }
            body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def _vim_quote(path: Path) -> str:
        return path.as_posix().replace("'", "''")

    plugin_quoted = _vim_quote(root / "vim" / "plugin" / "toas.vim")
    workdir_quoted = _vim_quote(tmp_path)
    python_quoted = _vim_quote(Path(sys.executable))
    session_quoted = _vim_quote(session)

    script = tmp_path / "repair.vim"
    script.write_text(
        rf"""set nocompatible hidden noswapfile
execute 'source ' . fnameescape('{plugin_quoted}')
let g:toas_workdir = '{workdir_quoted}'
let g:ToasTestLocalHostStartCmd = ['{python_quoted}', '-m', 'toas', 'host', 'serve', '--session', '{session_quoted}', '--stdio-json']
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'local_host'
execute 'edit ' . fnameescape('{session_quoted}')
for g:attempt in [1, 2]
  if {int(manual_watch)}
    call ToasStepAsync()
    call ToasWatch(g:toas_active_run_id, '--follow')
  else
    call ToasStep()
    let g:deadline = reltime()
    while index(['succeeded', 'failed', 'cancelled'], g:toas_last_run_status) < 0 && reltimefloat(reltime(g:deadline)) < 8.0
      sleep 20m
    endwhile
  endif
  let g:capture = {{'status': g:toas_last_run_status, 'text': join(getline(1, '$'), "\n")}}
  call writefile([json_encode(g:capture)], '{workdir_quoted}/attempt-' . g:attempt . '.json')
  write
endfor
qa!
""",
        encoding="utf-8",
    )
    with ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            env = {
                **os.environ,
                "HOME": str(tmp_path),
                "USERPROFILE": str(tmp_path),
                "XDG_CONFIG_HOME": str(tmp_path / ".config"),
                "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
                "TOAS_RPC_MODE": "off",
                "TOAS_LLM_API_KEY": "loopback",
                "TOAS_LLM_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
            }
            result = subprocess.run(
                ["vim", "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", script.as_posix()],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                text=True,
                timeout=25,
            )
            assert result.returncode == 0, result.stderr
        finally:
            server.shutdown()
            thread.join()
    first = json.loads((tmp_path / "attempt-1.json").read_text())
    second = json.loads((tmp_path / "attempt-2.json").read_text())
    assert first["status"] == "failed"
    assert "## TOAS:RUN" not in first["text"]
    assert "kind=rejected_response source=model.state potency=inert" in first["text"]
    assert first["text"].count(rejected) == 1
    assert second["status"] == "succeeded"
    assert "## TOAS:STATE/2" in second["text"]
    assert "repaired: true" in second["text"]
    assert corrected not in second["text"]

    assert len(packets) == 2 and packets[0]["state"] == packets[1]["state"]
    observation = packets[1]["observation"]
    assert "invalid state-step JSON response" in observation["format_rejection"]["error"]
    assert rejected in observation["tool_outcomes"][0]["result"][0]["content"]
