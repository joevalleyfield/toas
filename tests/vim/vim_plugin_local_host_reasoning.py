from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class _FakeReasoningHandler(BaseHTTPRequestHandler):
    server_version = "FakeLLM/1.0"
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/v1/chat/completions":
            self.send_response(404)
            self.end_headers()
            return
        _content_len = int(self.headers.get("Content-Length", "0"))
        _raw = self.rfile.read(_content_len)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        reasoning_payload = {
            "id": "chatcmpl-reasoning",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": "fake-model",
            "choices": [
                {
                    "index": 0,
                    "delta": {"reasoning_content": "Contemplating this\n"},
                    "finish_reason": None,
                }
            ],
        }
        answer_payload = {
            "id": "chatcmpl-reasoning",
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": "fake-model",
            "choices": [
                {"index": 0, "delta": {"content": "final answer\n"}, "finish_reason": None}
            ],
        }
        self.wfile.write(f"data: {json.dumps(reasoning_payload)}\n\n".encode())
        self.wfile.flush()
        self.wfile.write(f"data: {json.dumps(answer_payload)}\n\n".encode())
        self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def log_message(self, _format: str, *_args: object) -> None:
        return


def _start_fake_llm_server() -> tuple[ThreadingHTTPServer, threading.Thread, str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeReasoningHandler)
    thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    thread.start()
    host, port = server.server_address
    return server, thread, f"http://{host}:{port}/v1"


def _vim_quote(path: Path) -> str:
    return path.as_posix().replace("'", "''")


def run(vim_bin: str, timeout_s: float) -> dict[str, object]:
    root = Path(__file__).resolve().parents[2]
    server, thread, llm_base_url = _start_fake_llm_server()
    try:
        with tempfile.TemporaryDirectory(prefix="toas-vim-reasoning-") as td:
            tdp = Path(td)
            session_path = tdp / "session.md"
            session_path.write_text("## TOAS:USER\n\nshow reasoning\n", encoding="utf-8")
            out = tdp / "out.json"
            script = tdp / "script.vim"
            plugin_path = _vim_quote(root / "vim" / "plugin" / "toas.vim")
            host_python = _vim_quote(Path(sys.executable))
            session_quoted = _vim_quote(session_path)
            out_path = _vim_quote(out)
            script.write_text(
                "\n".join(
                    [
                        "set nocompatible",
                        "set hidden",
                        "set noswapfile",
                        "set shortmess+=I",
                        f"source {plugin_path}",
                        f"let g:toas_workdir = '{_vim_quote(tdp)}'",
                        f"execute 'cd! ' . fnameescape('{_vim_quote(tdp)}')",
                        f"let g:ToasTestLocalHostStartCmd = ['{host_python}', '-m', 'toas', 'host', 'serve', '--session', '{session_quoted}', '--stdio-json'] + (has('win32unix') ? [] : ['--owner-pid', string(getpid())])",
                        "let g:toas_step_nonblocking = 1",
                        "let g:toas_notice_enabled = 0",
                        "let g:toas_transport_mode = 'local_host'",
                        "let g:toas_watch_poll_sleep_ms = 5",
                        f"execute 'edit ' . fnameescape('{session_quoted}')",
                        "write",
                        "call ToasStepAsync()",
                        "let g:run_id = get(g:, 'toas_active_run_id', '')",
                        "if g:run_id !=# ''",
                        "  call ToasWatch(g:run_id, '--follow')",
                        "endif",
                        "let g:result = {",
                        "      \\ 'run_id': g:run_id,",
                        "      \\ 'status': get(g:, 'toas_last_run_status', ''),",
                        "      \\ 'error': get(g:, 'toas_last_error', ''),",
                        "      \\ 'transport': get(g:, 'toas_last_step_transport', ''),",
                        "      \\ 'text': join(getline(1, '$'), \"\\n\"),",
                        "      \\ }",
                        f"call writefile([json_encode(g:result)], '{out_path}')",
                        "qa!",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            env = dict(os.environ)
            env["HOME"] = str(tdp)
            env["USERPROFILE"] = str(tdp)
            env["XDG_CONFIG_HOME"] = str(tdp / ".config")
            env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
            env["PYTHONPATH"] = os.pathsep.join([str(root / "src"), env.get("PYTHONPATH", "")])
            env["TOAS_RPC_MODE"] = "off"
            env["TOAS_LLM_BASE_URL"] = llm_base_url
            env["TOAS_LLM_MODEL"] = "fake-model"
            env["TOAS_LLM_API_KEY"] = "not-needed"
            env["OPENAI_API_KEY"] = "not-needed"
            env["TOAS_STREAM_THINKING"] = "1"

            resolved_bin = (
                os.environ.get("TOAS_TEST_VIM_BIN", vim_bin) if vim_bin == "vim" else vim_bin
            )
            is_nvim = "nvim" in Path(resolved_bin).name.lower()
            headless_args = (
                ["--headless", "-Nu", "NONE", "-n", "-i", "NONE", "-S", script.as_posix()]
                if is_nvim
                else ["-Nu", "NONE", "-n", "-i", "NONE", "-es", "-S", script.as_posix()]
            )
            proc = subprocess.run(
                [resolved_bin, *headless_args],
                cwd=str(tdp),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_s,
            )
            if not out.exists():
                return {
                    "ok": False,
                    "result": None,
                    "stdout_tail": (proc.stderr + "\n" + proc.stdout)[-1200:],
                }
            result = json.loads(out.read_text(encoding="utf-8").strip())
            ok = (
                result.get("run_id", "") != ""
                and result.get("status") == "succeeded"
                and result.get("transport") == "local_host_async"
                and "## TOAS:THINKING" in result.get("text", "")
                and "Contemplating this" in result.get("text", "")
                and "## /TOAS:THINKING" in result.get("text", "")
                and "final answer" in result.get("text", "")
            )
            return {"ok": ok, "result": result}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1.0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vim-bin", default="vim")
    ap.add_argument("--timeout-s", type=float, default=20.0)
    ns = ap.parse_args()
    out = run(ns.vim_bin, ns.timeout_s)
    print(json.dumps(out, sort_keys=True))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
