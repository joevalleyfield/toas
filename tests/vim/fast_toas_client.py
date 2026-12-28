"""Lightweight stdlib-only client shim for the warm test-only toas CLI worker."""

from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import sys

_FAST_SUBCOMMANDS = frozenset({"outline", "flip-view", "recover", "board"})


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise EOFError("fast_toas_cmd worker closed connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def main() -> int:
    port = int(sys.argv[1])
    argv = sys.argv[2:]
    if not argv or argv[0] not in _FAST_SUBCOMMANDS:
        return subprocess.call([sys.executable, "-m", "toas", *argv])
    stdin_bytes = sys.stdin.buffer.read() if ("--stdin" in argv or "-" in argv) else b""
    payload = json.dumps(
        {
            "cwd": os.getcwd(),
            "argv": argv,
            "env": dict(os.environ),
            "stdin_b64": base64.b64encode(stdin_bytes).decode("ascii"),
        }
    ).encode("utf-8")

    with socket.create_connection(("127.0.0.1", port), timeout=30.0) as sock:
        sock.sendall(struct.pack(">I", len(payload)) + payload)
        header = _recv_exact(sock, 4)
        (resp_len,) = struct.unpack(">I", header)
        resp = json.loads(_recv_exact(sock, resp_len).decode("utf-8"))

    stdout_bytes = base64.b64decode(resp["stdout_b64"])
    stderr_bytes = base64.b64decode(resp["stderr_b64"])
    if stdout_bytes:
        sys.stdout.buffer.write(stdout_bytes)
        sys.stdout.buffer.flush()
    if stderr_bytes:
        sys.stderr.buffer.write(stderr_bytes)
        sys.stderr.buffer.flush()
    return int(resp["rc"])


if __name__ == "__main__":
    raise SystemExit(main())
