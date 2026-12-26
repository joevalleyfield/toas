from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from vim_terminal import EOF, spawn

_FAKE_LLM_SCRIPT = """
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

root = Path(sys.argv[1])
gates = {"A": root / "release_a", "B": root / "release_b"}

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self.send_response(404); self.end_headers(); return
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode("utf-8", "replace")
        msgs = json.loads(raw).get("messages", [])
        text = "\\n".join(str(m.get("content", "")) for m in msgs if m.get("role") == "user")
        key = "A" if "PROMPT_A" in text else "B"
        deadline = time.monotonic() + 15.0
        while not gates[key].exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        for ch in (f"Reply {key} ", "done\\n"):
            p = {"id": f"c-{key}", "object": "chat.completion.chunk", "created": int(time.time()), "model": "fake-model", "choices": [{"index": 0, "delta": {"content": ch}, "finish_reason": None}]}
            self.wfile.write(f"data: {json.dumps(p)}\\n\\n".encode()); self.wfile.flush()
        self.wfile.write(b"data: [DONE]\\n\\n"); self.wfile.flush()
    def log_message(self, *_): return

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
print(srv.server_address[1], flush=True)
srv.serve_forever(poll_interval=0.02)
"""


def test_vim_toas_board_vsplit_render_dismiss_jump_and_toggle(tmp_path: Path) -> None:
    script = Path(__file__).with_name("board_vsplit.vim").resolve()
    repo = script.parents[2]
    args = ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()]
    child = spawn(
        "vim",
        args,
        cwd=str(tmp_path),
        env={
            **os.environ,
            "TOAS_TEST_REPO": repo.as_posix(),
            "TOAS_TEST_PYTHON": sys.executable,
        },
    )
    try:
        child.expect(EOF)
    finally:
        child.close()
    errors = tmp_path / "board-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")


@pytest.mark.slow
def test_vim_concurrent_runs_and_hidden_finalization(tmp_path: Path) -> None:
    # Keep the pytest process single-threaded before pexpect.spawn (os.forkpty).
    llm_proc = subprocess.Popen(
        [sys.executable, "-c", _FAKE_LLM_SCRIPT, str(tmp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert llm_proc.stdout is not None
    port = int(llm_proc.stdout.readline().strip())

    script = Path(__file__).with_name("concurrent_runs.vim").resolve()
    repo = script.parents[2]
    try:
        child = spawn(
            "vim",
            ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()],
            cwd=str(tmp_path),
            timeout=25.0,
            env={
                **os.environ,
                "HOME": str(tmp_path),
                "USERPROFILE": str(tmp_path),
                "PYTHONPATH": os.pathsep.join(
                    [str(repo / "src"), os.environ.get("PYTHONPATH", "")]
                ),
                "TOAS_TEST_REPO": repo.as_posix(),
                "TOAS_TEST_PYTHON": Path(sys.executable).as_posix(),
                "TOAS_RPC_MODE": "off",
                "TOAS_LLM_BASE_URL": f"http://127.0.0.1:{port}/v1",
                "TOAS_LLM_MODEL": "fake-model",
                "TOAS_LLM_API_KEY": "not-needed",
                "OPENAI_API_KEY": "not-needed",
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
            },
        )
        try:
            child.expect(EOF)
        finally:
            child.close()
        errors = tmp_path / "concurrent-errors.txt"
        assert errors.exists(), child.before
        assert child.exitstatus == 0, errors.read_text(encoding="utf-8")
    finally:
        llm_proc.terminate()
        llm_proc.wait(timeout=5)
