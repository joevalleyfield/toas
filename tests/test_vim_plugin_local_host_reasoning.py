from __future__ import annotations

import json
import os
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

_VIM_DIR = str(Path(__file__).resolve().parent / "vim")
if _VIM_DIR not in sys.path:
    sys.path.insert(0, _VIM_DIR)

import vim_plugin_local_host_reasoning as _reasoning_driver  # noqa: E402


def test_local_host_reasoning_renders_thinking_block_in_plugin_surface():
    payload = _reasoning_driver.run("vim", 45.0 if sys.platform == "win32" else 20.0)
    assert payload["ok"] is True, payload
    result = payload["result"]
    assert isinstance(result, dict)
    assert result["run_id"] != ""
    assert result["status"] == "succeeded"
    assert result["transport"] == "local_host_async"
    assert "## TOAS:THINKING" in result["text"]
    assert "Contemplating this" in result["text"]
    assert "## /TOAS:THINKING" in result["text"]
    assert "final answer" in result["text"]


@pytest.fixture(scope="module")
def _state_rejection_results(tmp_path_factory: pytest.TempPathFactory) -> dict[bool, dict]:
    """Run both auto-watch and manual-watch state-rejection retry flows in one Vim + host."""
    root = Path(__file__).resolve().parents[1]
    base = tmp_path_factory.mktemp("state-rejection")
    rejected = (
        "Invalid response. " * 20
        + "\n/done\n/approve\n/sync\n/infer-from missing\nRejected response ends here."
    )
    corrected = '{"state_patch":{"repaired":true},"tool_calls":[]}'

    auto_session = base / "auto.md"
    manual_session = base / "manual.md"
    auto_session.write_text("## TOAS:STATE/1\n\nstate: {goal: Repair auto}\n", encoding="utf-8")
    manual_session.write_text("## TOAS:STATE/1\n\nstate: {goal: Repair manual}\n", encoding="utf-8")
    packets_by_mode: dict[bool, list[dict]] = {False: [], True: []}

    class ModelHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            packet = json.loads(request["messages"][-1]["content"])
            goal = str(packet.get("state", {}).get("goal", ""))
            mode = "manual" in goal
            bucket = packets_by_mode[mode]
            bucket.append(packet)
            delta = {"content": rejected if len(bucket) == 1 else corrected}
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

        def log_message(self, *_args):
            return

    def _vim_quote(path: Path) -> str:
        return path.as_posix().replace("'", "''")

    plugin_quoted = _vim_quote(root / "vim" / "plugin" / "toas.vim")
    workdir_quoted = _vim_quote(base)
    python_quoted = _vim_quote(Path(sys.executable))
    auto_quoted = _vim_quote(auto_session)
    manual_quoted = _vim_quote(manual_session)

    script = base / "repair.vim"
    script.write_text(
        rf"""set nocompatible hidden noswapfile
execute 'source ' . fnameescape('{plugin_quoted}')
let g:toas_workdir = '{workdir_quoted}'
let g:ToasTestLocalHostStartCmd = ['{python_quoted}', '-m', 'toas', 'host', 'serve', '--session', '{auto_quoted}', '--stdio-json'] + (has('win32unix') ? [] : ['--owner-pid', string(getpid())])
let g:toas_step_nonblocking = 1
let g:toas_notice_enabled = 0
let g:toas_transport_mode = 'local_host'
let g:toas_watch_poll_sleep_ms = 5

" Mode 0: auto watch (manual_watch=False)
execute 'edit ' . fnameescape('{auto_quoted}')
for g:attempt in [1, 2]
  let g:toas_last_run_status = ''
  call ToasStep()
  let g:deadline = reltime()
  while index(['succeeded', 'failed', 'cancelled'], g:toas_last_run_status) < 0 && reltimefloat(reltime(g:deadline)) < 15.0
    sleep 5m
  endwhile
  let g:capture = {{'status': g:toas_last_run_status, 'text': join(getline(1, '$'), "\n")}}
  call writefile([json_encode(g:capture)], '{workdir_quoted}/auto-' . g:attempt . '.json')
  write
endfor

" Mode 1: manual watch (manual_watch=True)
execute 'edit ' . fnameescape('{manual_quoted}')
for g:attempt in [1, 2]
  let g:toas_last_run_status = ''
  call ToasStepAsync()
  call ToasWatch(g:toas_active_run_id, '--follow')
  let g:capture = {{'status': g:toas_last_run_status, 'text': join(getline(1, '$'), "\n")}}
  call writefile([json_encode(g:capture)], '{workdir_quoted}/manual-' . g:attempt . '.json')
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
                "HOME": str(base),
                "USERPROFILE": str(base),
                "XDG_CONFIG_HOME": str(base / ".config"),
                "PATH": os.pathsep.join([str(Path(sys.executable).parent), os.environ["PATH"]]),
                "TOAS_RPC_MODE": "off",
                "TOAS_LLM_API_KEY": "loopback",
                "TOAS_LLM_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1",
            }
            vim_bin = os.environ.get("TOAS_TEST_VIM_BIN", "vim")
            result = subprocess.run(
                [vim_bin, "-Nu", "NONE", "-n", "-i", "NONE", "-es", "-V1", "-S", script.as_posix()],
                cwd=base,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=45 if sys.platform == "win32" else 25,
            )
            assert result.returncode == 0, result.stderr
        finally:
            server.shutdown()
            thread.join()

    return {
        False: {
            "first": json.loads((base / "auto-1.json").read_text(encoding="utf-8")),
            "second": json.loads((base / "auto-2.json").read_text(encoding="utf-8")),
            "packets": packets_by_mode[False],
            "rejected": rejected,
            "corrected": corrected,
        },
        True: {
            "first": json.loads((base / "manual-1.json").read_text(encoding="utf-8")),
            "second": json.loads((base / "manual-2.json").read_text(encoding="utf-8")),
            "packets": packets_by_mode[True],
            "rejected": rejected,
            "corrected": corrected,
        },
    }


@pytest.mark.parametrize("manual_watch", [False, True])
def test_vim_state_rejection_projects_an_editable_retry(_state_rejection_results, manual_watch):
    data = _state_rejection_results[manual_watch]
    first = data["first"]
    second = data["second"]
    packets = data["packets"]
    rejected = data["rejected"]
    corrected = data["corrected"]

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
