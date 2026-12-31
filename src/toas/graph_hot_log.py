"""Verified, read-only snapshots for long-lived readers of the hot journal."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .graph_io_edges import read_log

_TAIL_BYTES = 256
_FileKey = tuple[int, int, int, int, int]


def _file_key(path: Path) -> _FileKey:
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size


@dataclass(frozen=True)
class _Snapshot:
    key: _FileKey
    tail: bytes
    events: list[dict]

    def extend(self, path: Path, key: _FileKey) -> _Snapshot | None:
        size = self.key[-1]
        if key[:2] != self.key[:2] or size <= 0 or key[-1] <= size:
            return None
        # A valid final JSON value without LF is not yet a safe append boundary.
        if not self.tail.endswith(b"\n"):
            return None
        with path.open("rb") as stream:
            stream.seek(size - len(self.tail))
            if stream.read(len(self.tail)) != self.tail:
                return None
            delta = stream.read(key[-1] - size)
        try:
            added = [json.loads(line) for line in delta.decode("utf-8").split("\n") if line.strip()]
        except ValueError:
            return None
        return _Snapshot(key, (self.tail + delta)[-_TAIL_BYTES:], [*self.events, *added])


def _full_snapshot(path: Path, key: _FileKey) -> _Snapshot:
    events = read_log(str(path))
    with path.open("rb") as stream:
        stream.seek(max(0, key[-1] - _TAIL_BYTES))
        tail = stream.read(_TAIL_BYTES)
    return _Snapshot(key, tail, events)


class HotLogReader:
    """Share immutable-by-convention records. Writers must use fresh read_log under lock."""

    def __init__(self) -> None:
        self._snapshots: dict[Path, _Snapshot] = {}

    def read(self, path: Path) -> list[dict]:
        """An unchanged file returns the same list. Appends publish a new list."""
        try:
            key = _file_key(path)
            cached = self._snapshots.get(path)
            if cached and cached.key == key:
                return cached.events
            updated = cached.extend(path, key) if cached else None
            snapshot = updated or _full_snapshot(path, key)
            if _file_key(path) != key:
                # A concurrent writer invalidated the sampled bytes. Never publish
                # an index under a file key that did not cover the whole read.
                self._snapshots.pop(path, None)
                return read_log(str(path))
        except FileNotFoundError:
            self._snapshots.pop(path, None)
            return []
        self._snapshots[path] = snapshot
        return snapshot.events
