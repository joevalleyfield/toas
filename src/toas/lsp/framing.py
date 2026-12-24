"""LSP Content-Length JSON-RPC framing and cross-platform file URI helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname


def encode_lsp_message(message: dict[str, Any]) -> bytes:
    """Encode a JSON-RPC payload with an LSP Content-Length header."""
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def read_lsp_message(stream: BinaryIO) -> dict[str, Any] | None:
    """Read one LSP JSON-RPC message from a binary stream, or None on EOF."""
    content_length = _read_content_length(stream)
    if content_length is None:
        return None
    body = stream.read(content_length)
    if len(body) < content_length:
        return None
    parsed = json.loads(body.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("LSP message must be a JSON object")
    return parsed


def _read_content_length(stream: BinaryIO) -> int | None:
    content_length: int | None = None
    while True:
        raw_line = stream.readline()
        if not raw_line:
            return None
        if raw_line in (b"\r\n", b"\n"):
            break
        key, sep, value = raw_line.decode("ascii", errors="replace").partition(":")
        if sep and key.strip().lower() == "content-length":
            content_length = int(value.strip())
    if content_length is None or content_length <= 0:
        return None
    return content_length


def uri_to_path(uri: str) -> Path:
    """Convert a file:// URI to a local Path on POSIX or Windows."""
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        return Path(uri)
    raw_path = unquote(parsed.path)
    if parsed.netloc and parsed.netloc not in {"", "localhost"}:
        return Path(url2pathname(f"//{parsed.netloc}{raw_path}"))
    return Path(url2pathname(raw_path))
