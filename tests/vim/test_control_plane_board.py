from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fast_toas_cmd import fast_toas_env
from vim_terminal import EOF, spawn


def test_vim_toas_board_vsplit_render_dismiss_jump_and_toggle(tmp_path: Path) -> None:
    script = Path(__file__).with_name("board_vsplit.vim").resolve()
    repo = script.parents[2]
    args = ["-Nu", "NONE", "-i", "NONE", "-n", "-S", script.as_posix()]
    child = spawn(
        "vim",
        args,
        cwd=str(tmp_path),
        env=fast_toas_env(
            {
                **os.environ,
                "TOAS_TEST_REPO": repo.as_posix(),
                "TOAS_TEST_PYTHON": sys.executable,
            }
        ),
    )
    try:
        child.expect(EOF)
    finally:
        child.close()
    errors = tmp_path / "board-errors.txt"
    assert errors.exists(), child.before
    assert child.exitstatus == 0, errors.read_text(encoding="utf-8")


def _run_concurrent_vim_scenario(
    tmp_path: Path,
    script_name: str,
    errors_name: str,
    *,
    timeout_s: float = 25.0,
) -> None:
    gates = {"A": tmp_path / "release_a", "B": tmp_path / "release_b"}

    class FakeLlmHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/v1/chat/completions":
                self.send_response(404)
                self.end_headers()
                return
            raw = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode(
                "utf-8", "replace"
            )
            msgs = json.loads(raw).get("messages", [])
            text = "\n".join(str(m.get("content", "")) for m in msgs if m.get("role") == "user")
            if "PROMPT_A_2" in text:
                label, gated = "A_2", False
            elif "PROMPT_A" in text:
                label, gated = "A", True
            elif "PROMPT_B_2" in text:
                label, gated = "B_2", False
            else:
                (tmp_path / "llm_b_called").write_text("called\n", encoding="utf-8")
                label, gated = "B", True
            if gated:
                gate = gates["A"] if label == "A" else gates["B"]
                deadline = time.monotonic() + 15.0
                while not gate.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for ch in (f"Reply {label} ", "done\n"):
                p = {
                    "id": f"c-{label}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "model": "fake-model",
                    "choices": [{"index": 0, "delta": {"content": ch}, "finish_reason": None}],
                }
                self.wfile.write(f"data: {json.dumps(p)}\n\n".encode())
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()

        def log_message(self, *_args: object) -> None:
            return

    script = Path(__file__).with_name(script_name).resolve()
    repo = script.parents[2]
    vim_bin = os.environ.get("TOAS_TEST_VIM_BIN", "vim")

    with ThreadingHTTPServer(("127.0.0.1", 0), FakeLlmHandler) as server:
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        thread.start()
        try:
            port = server.server_address[1]
            proc = subprocess.run(
                [vim_bin, "-Nu", "NONE", "-i", "NONE", "-n", "-es", "-S", script.as_posix()],
                cwd=str(tmp_path),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_s,
                env=fast_toas_env(
                    {
                        **os.environ,
                        "HOME": str(tmp_path),
                        "USERPROFILE": str(tmp_path),
                        "XDG_CONFIG_HOME": str(tmp_path / ".config"),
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
                    }
                ),
            )
        finally:
            server.shutdown()
            thread.join(timeout=2.0)

    errors = tmp_path / errors_name
    assert errors.exists(), proc.stderr + "\n" + proc.stdout
    assert proc.returncode == 0, errors.read_text(encoding="utf-8") + "\n" + proc.stderr


@pytest.mark.slow
def test_vim_concurrent_runs_and_hidden_finalization(tmp_path: Path) -> None:
    _run_concurrent_vim_scenario(tmp_path, "concurrent_runs.vim", "concurrent-errors.txt")


@pytest.mark.slow
def test_vim_waiting_run_board_cancel_and_recovery(tmp_path: Path) -> None:
    _run_concurrent_vim_scenario(
        tmp_path, "waiting_board_cancel_recovery.vim", "waiting-board-errors.txt", timeout_s=35.0
    )
