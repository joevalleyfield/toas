from __future__ import annotations

import json
import re
import time
from gzip import open as gzip_open
from pathlib import Path

from .graph_integrity_edges import _logical_history_segment_paths
from .graph_journal_lock_edges import journal_write_lock
from .graph_rotation_edges import recover_staged_rollover_carryover


def _read_jsonl_records(path: Path) -> list[dict]:
    open_fn = gzip_open if path.suffix == ".gz" else open
    with open_fn(str(path), "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _segment_source_id(segment_path: Path) -> str:
    match = re.fullmatch(r"(\d+)-events\.jsonl(\.gz)?", segment_path.name)
    return match.group(1) if match is not None else str(segment_path.resolve())


def utc_epoch_seconds() -> int:
    return int(time.time())


def read_log(path: str, *, recover: bool = True) -> list[dict]:
    if recover:
        recover_staged_rollover_carryover(path)
    p = Path(path)
    if not p.exists():
        return []
    return _read_jsonl_records(p)


def append_nodes(path: str, nodes: list[dict]) -> None:
    if not nodes:
        return
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with journal_write_lock(path):
        with open(path, "a", encoding="utf-8") as f:
            for n in nodes:
                f.write(json.dumps(n, ensure_ascii=False) + "\n")


def selected_history_sources(
    path: str,
    source_tokens: list[str] | None,
) -> list[tuple[str, list[dict]]]:
    hot_path = Path(path)
    tokens = source_tokens or ["hot"]
    selected_paths: list[tuple[str, Path]] = []
    for token in tokens:
        if token == "hot":
            selected_paths.append(("hot", hot_path))
        elif token == "segments":
            selected_paths.extend(
                (_segment_source_id(segment_path), segment_path)
                for segment_path in _logical_history_segment_paths(hot_path)
            )
        elif token in {"all", "cold", "local", "workspace"}:
            raise ValueError(f"reserved source selector {token!r}")
        else:
            source_path = Path(token)
            if not source_path.exists():
                raise ValueError(f"source path does not exist: {token}")
            selected_paths.append((str(source_path.resolve()), source_path))

    seen_paths: set[Path] = set()
    selected_histories: list[tuple[str, list[dict]]] = []
    for source_id, source_path in selected_paths:
        resolved = source_path.resolve()
        if resolved in seen_paths:
            raise ValueError(f"duplicate source path: {source_path}")
        seen_paths.add(resolved)
        selected_histories.append((source_id, _read_jsonl_records(source_path)))
    return selected_histories


def read_logical_history(path: str) -> list[dict]:
    hot_path = Path(path)
    sources = _logical_history_segment_paths(hot_path)
    if hot_path.exists():
        sources.append(hot_path)

    events: list[dict] = []
    for ordinal, source_path in enumerate(sources):
        source_events: list[dict] = []
        for record in _read_jsonl_records(source_path):
            if record.get("kind") == "rollover_carryover":
                # The writer places this boundary after a copy of records from
                # the preceding source. Retain that prefix if this is the only
                # surviving start of history.
                if ordinal > 0:
                    source_events.clear()
            else:
                source_events.append(record)
        events.extend(source_events)
    return events
