"""Expire workspace spills after a successful session continuation."""

import re
import stat
import time
from contextlib import suppress
from pathlib import Path

_BLOCK_ID = r"ib_[a-zA-Z0-9_-]+"
_SPILL_NAME = re.compile(rf"{_BLOCK_ID}\.txt")
_SPILL_REFERENCE = re.compile(rf"(?<![a-zA-Z0-9_-]){_BLOCK_ID}(?![a-zA-Z0-9_-])")
_MAX_AGE_SECONDS = 14 * 24 * 60 * 60


def _working_references(
    workdir: Path, predecessor: Path, managed_paths: tuple[str, ...]
) -> set[str]:
    # CLI step can strip configured or bound path strings.
    paths = {workdir / name for path in managed_paths for name in (path, path.strip()) if name}
    paths.update(path for path in (workdir / ".toas").iterdir() if path.match("session*.md"))
    references: set[str] = set()
    for path in paths:
        with suppress(FileNotFoundError):
            resolved = path.resolve(strict=True)
            if resolved != predecessor and stat.S_ISREG(resolved.stat().st_mode):
                references.update(_SPILL_REFERENCE.findall(resolved.read_text(encoding="utf-8")))
    return references


def prune_continuation_spills(
    *,
    workdir: Path,
    predecessor: Path,
    predecessor_text: str,
    managed_paths: tuple[str, ...],
) -> None:
    scratch = workdir / ".toas" / "scratch"
    # Cleanup is best effort after commit. An unreadable working transcript
    # leaves references uncertain, so scan all of them before unlinking.
    with suppress(OSError, RuntimeError, ValueError):
        if scratch.resolve(strict=True) != scratch:
            return
        cutoff = time.time() - _MAX_AGE_SECONDS
        predecessor_refs = set(_SPILL_REFERENCE.findall(predecessor_text))
        candidates = {
            path: details
            for path in scratch.iterdir()
            if _SPILL_NAME.fullmatch(path.name)
            and stat.S_ISREG((details := path.lstat()).st_mode)
            and (path.stem in predecessor_refs or details.st_mtime < cutoff)
        }
        protected = _working_references(workdir, predecessor, managed_paths)
        for path, details in candidates.items():
            if path.stem not in protected and path.lstat() == details:
                path.unlink()
