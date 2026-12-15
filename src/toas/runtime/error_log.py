import json
import logging
import math
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..graph_journal_lock_edges import journal_write_lock

logger = logging.getLogger(__name__)

_PRUNE_THRESHOLD_BYTES = 512 * 1024
_RETENTION_SECONDS = 14 * 86400


def _expired(line: bytes, cutoff: float) -> bool:
    try:
        record = json.loads(line)
    except (ValueError, RecursionError):
        return False
    timestamp = record.get("ts") if isinstance(record, dict) else None
    if type(timestamp) is int:
        return timestamp < cutoff
    return type(timestamp) is float and math.isfinite(timestamp) and timestamp < cutoff


def _prune(path: Path, cutoff: float) -> None:
    with path.open("rb") as source:
        lines = source.readlines()
    retained = [line for line in lines if not _expired(line, cutoff)]
    if len(retained) == len(lines):
        return

    output = NamedTemporaryFile(dir=path.parent, prefix=".error.log.", delete=False)
    temporary = Path(output.name)
    try:
        with output:
            output.writelines(retained)
        temporary.chmod(path.stat().st_mode & 0o777)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def error_log(payload: dict, *, workdir: str | None = None) -> None:
    """Append an always-on diagnostic and prune expired records past the size threshold."""
    base = Path(workdir) if isinstance(workdir, str) and workdir.strip() else Path.cwd()
    path = (base / ".toas" / "error.log").resolve()
    with journal_write_lock(path):
        record = dict(payload)
        record["ts"] = time.time()
        line = json.dumps(record, default=str).encode() + b"\n"
        with path.open("a+b") as log:
            if log.tell():
                log.seek(-1, os.SEEK_END)
                if log.read(1) != b"\n":
                    log.write(b"\n")
            log.write(line)
            size = log.tell()
        if size > _PRUNE_THRESHOLD_BYTES:
            try:
                _prune(path, record["ts"] - _RETENTION_SECONDS)
            except OSError:
                logger.warning("Could not prune diagnostics at %s", path, exc_info=True)
