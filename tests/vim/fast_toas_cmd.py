"""Persistent warm `toas.cli.main` worker for Vim/Neovim integration tests.

Avoids paying repeated Python + `toas` import startup (~150-300ms per call) when
a Vim script invokes `g:toas_cmd` many times (e.g. outline, flip-view, board,
recover) while still executing real Vim subprocesses and real `toas.cli.main`.
"""

from __future__ import annotations

import atexit
import base64
import io
import json
import os
import socket
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

_CLIENT_PATH = Path(__file__).with_name("fast_toas_client.py").resolve()
_REPO_ROOT = Path(__file__).resolve().parents[2]

_WORKER_PROC: subprocess.Popen[str] | None = None
_WORKER_PORT: int | None = None


def _recv_exact(conn: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = conn.recv(remaining)
        if not chunk:
            raise EOFError("client closed connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _handle_request(req: dict[str, Any]) -> dict[str, Any]:
    from toas import cli

    orig_cwd = os.getcwd()
    orig_argv = list(sys.argv)
    orig_env = dict(os.environ)
    orig_stdin, orig_stdout, orig_stderr = sys.stdin, sys.stdout, sys.stderr

    stdin_buf = io.BytesIO(base64.b64decode(req["stdin_b64"]))
    stdout_buf = io.BytesIO()
    stderr_buf = io.BytesIO()

    rc = 0
    try:
        os.chdir(req["cwd"])
        os.environ.clear()
        os.environ.update(req["env"])
        sys.argv = ["toas", *req["argv"]]
        sys.stdin = io.TextIOWrapper(stdin_buf, encoding="utf-8", errors="replace")
        sys.stdout = io.TextIOWrapper(
            stdout_buf, encoding="utf-8", errors="replace", write_through=True
        )
        sys.stderr = io.TextIOWrapper(
            stderr_buf, encoding="utf-8", errors="replace", write_through=True
        )
        try:
            cli.main()
        except SystemExit as exc:
            code = exc.code
            if code is None:
                rc = 0
            elif isinstance(code, int):
                rc = code
            else:
                sys.stderr.write(f"{code}\n")
                rc = 1
        except Exception as exc:  # pragma: no cover - defensive worker guard
            sys.stderr.write(f"{type(exc).__name__}: {exc}\n")
            rc = 1
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            out_bytes = stdout_buf.getvalue()
            err_bytes = stderr_buf.getvalue()
    finally:
        sys.stdin, sys.stdout, sys.stderr = orig_stdin, orig_stdout, orig_stderr
        sys.argv = orig_argv
        os.environ.clear()
        os.environ.update(orig_env)
        os.chdir(orig_cwd)

    return {
        "rc": rc,
        "stdout_b64": base64.b64encode(out_bytes).decode("ascii"),
        "stderr_b64": base64.b64encode(err_bytes).decode("ascii"),
    }


def _serve_forever() -> None:
    # Pre-import toas.cli once so subsequent requests execute in milliseconds.
    from toas import cli  # noqa: F401

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(32)
        port = srv.getsockname()[1]
        print(port, flush=True)
        while True:
            conn, _ = srv.accept()
            with conn:
                try:
                    header = _recv_exact(conn, 4)
                    (req_len,) = struct.unpack(">I", header)
                    req = json.loads(_recv_exact(conn, req_len).decode("utf-8"))
                except EOFError:
                    continue
                resp = _handle_request(req)
                data = json.dumps(resp).encode("utf-8")
                conn.sendall(struct.pack(">I", len(data)) + data)


def _shutdown_worker() -> None:
    global _WORKER_PROC, _WORKER_PORT
    proc = _WORKER_PROC
    _WORKER_PROC = None
    _WORKER_PORT = None
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def get_fast_toas_cmd() -> list[str]:
    """Return a `g:toas_cmd` argv list backed by a warm persistent worker."""
    global _WORKER_PROC, _WORKER_PORT
    if _WORKER_PROC is None or _WORKER_PROC.poll() is not None or _WORKER_PORT is None:
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(_REPO_ROOT / "src"), env.get("PYTHONPATH", "")])
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--serve"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        assert proc.stdout is not None
        port_line = proc.stdout.readline().strip()
        if not port_line:
            err = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"fast_toas_cmd worker failed to start: {err}")
        _WORKER_PROC = proc
        _WORKER_PORT = int(port_line)
        atexit.register(_shutdown_worker)
    return [sys.executable, "-S", _CLIENT_PATH.as_posix(), str(_WORKER_PORT)]


def fast_toas_env(base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return an env dict with `TOAS_TEST_CMD_JSON` set for `.vim` drivers."""
    env = dict(os.environ if base_env is None else base_env)
    env["TOAS_TEST_CMD_JSON"] = json.dumps(get_fast_toas_cmd())
    return env


if __name__ == "__main__":
    if "--serve" in sys.argv:
        _serve_forever()
