import json
import logging
import os
import time
from pathlib import Path

from ..graph_journal_lock_edges import journal_write_lock

logger = logging.getLogger(__name__)

_ROTATE_THRESHOLD_BYTES = 512 * 1024
_MAX_BACKUPS = 3


def _rotate(path: Path) -> None:
    for idx in range(_MAX_BACKUPS, 1, -1):
        src = path.with_name(f"{path.name}.{idx - 1}")
        if src.exists():
            os.replace(src, path.with_name(f"{path.name}.{idx}"))
    os.replace(path, path.with_name(f"{path.name}.1"))


def error_log(payload: dict, *, workdir: str | None = None) -> None:
    """Append an always-on diagnostic and rotate past the size threshold."""
    base = Path(workdir) if isinstance(workdir, str) and workdir.strip() else Path.cwd()
    path = (base / ".toas" / "error.log").resolve()
    with journal_write_lock(path):
        if path.exists() and path.stat().st_size >= _ROTATE_THRESHOLD_BYTES:
            try:
                _rotate(path)
            except OSError:
                logger.warning("Could not rotate diagnostics at %s", path, exc_info=True)
        record = dict(payload)
        record["ts"] = time.time()
        line = json.dumps(record, default=str).encode() + b"\n"
        with path.open("a+b") as log:
            if log.tell():
                log.seek(-1, os.SEEK_END)
                if log.read(1) != b"\n":
                    log.write(b"\n")
            log.write(line)
